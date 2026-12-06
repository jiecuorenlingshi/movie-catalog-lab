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
    const code=$('#authCode').value.trim();
    await api(`auth/${accountMode}`,{username:$('#authUsername').value.trim(),password:$('#authPassword').value,code:code||undefined});
    $('#authPassword').value='';$('#authCode').value=''; location.replace(location.pathname);
  }catch(error){
    $('#authError').textContent=error.message;
    if(error.totpRequired){$('#authCodeLabel').hidden=false;$('#authCode').hidden=false;$('#authCode').focus();}
  }finally{$('#authSubmit').disabled=false;}
};
$('#logoutAccount').onclick=async()=>{
  try{await api('auth/logout',{});location.replace(location.pathname);}catch(error){toast(error.message);}
};
$('#openPassword').onclick=()=>{
  const form=$('#passwordForm');form.hidden=!form.hidden;
  $('#passwordNote').textContent=form.hidden?'':'更新后所有设备都需要重新登录。';
  if(!form.hidden)$('#oldPassword').focus();
};
$('#passwordForm').onsubmit=async event=>{
  event.preventDefault();
  const note=$('#passwordNote'),button=event.submitter;
  note.textContent='';if(button)button.disabled=true;
  try{
    await api('auth/password',{old:$('#oldPassword').value,new:$('#newPassword').value});
    $('#oldPassword').value=$('#newPassword').value='';
    note.textContent='密码已更新，正在重新登录…';
    setTimeout(()=>location.replace(location.pathname),800);
  }catch(error){note.textContent=error.message;}
  finally{if(button)button.disabled=false;}
};
$('#openTotp').onclick=async()=>{
  const form=$('#totpForm');
  if(!form.hidden){form.hidden=true;return;}
  form.hidden=false;$('#totpNote').textContent='';$('#totpSubmit').disabled=false;
  const enabled=Boolean(state.boot?.account?.totp_enabled);
  $('#totpSecretWrap').hidden=true;$('#totpUri').hidden=true;
  $('#totpCodeLabel').hidden=false;$('#totpCode').hidden=false;$('#totpCode').value='';
  $('#totpPasswordLabel').hidden=!enabled;$('#totpPassword').hidden=!enabled;$('#totpPassword').value='';
  $('#totpSubmit').textContent=enabled?'关闭两步验证':'启用两步验证';
  state.totpEnabled=enabled;
  if(enabled){$('#totpNote').textContent='两步验证已开启。输入当前密码可以关闭。';$('#totpPassword').focus();return;}
  try{
    const data=await api('auth/2fa/start',{});
    state.totpDraft=data.secret;
    $('#totpSecret').textContent=data.secret;
    $('#totpSecretWrap').hidden=false;
    $('#totpUri').href=data.uri;$('#totpUri').hidden=false;
    $('#totpNote').textContent='已生成新密钥。把它加进验证器（或点下面的链接），再输入一次 6 位验证码完成启用。';
    $('#totpCode').focus();
  }catch(error){$('#totpNote').textContent=error.message;form.hidden=true;}
};
$('#totpForm').onsubmit=async event=>{
  event.preventDefault();
  const note=$('#totpNote'),button=$('#totpSubmit');
  note.textContent='';button.disabled=true;
  try{
    if(state.totpEnabled){
      await api('auth/2fa/disable',{password:$('#totpPassword').value});
      note.textContent='两步验证已关闭，正在刷新…';
      setTimeout(()=>location.replace(location.pathname),900);
      return;
    }
    const result=await api('auth/2fa/enable',{code:$('#totpCode').value.trim()});
    state.boot.account.totp_enabled=true;state.totpEnabled=true;
    $('#totpSubmit').textContent='关闭两步验证';
    $('#totpPasswordLabel').hidden=false;$('#totpPassword').hidden=false;
    showRecoveryCodes(result.recovery_codes);
    note.textContent='两步验证已启用。下面是一次性恢复码，请现在保存。';
  }catch(error){note.textContent=error.message;button.disabled=false;}
};
function showRecoveryCodes(codes){
  const wrap=$('#totpCodesWrap'),list=$('#totpCodes');
  if(!codes||!codes.length){wrap.hidden=true;return;}
  list.innerHTML=codes.map(code=>`<li><code>${esc(code)}</code></li>`).join('');
  wrap.hidden=false;
}
$('#regenRecovery').onclick=async()=>{
  const note=$('#totpNote'),password=$('#totpPassword').value;
  if(!password){note.textContent='重新生成前请输入当前密码。';$('#totpPassword').focus();return;}
  try{
    const data=await api('auth/2fa/recovery',{password});
    showRecoveryCodes(data.codes);
    note.textContent='旧恢复码已全部作废，这是新的一批。';
  }catch(error){note.textContent=error.message;}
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
