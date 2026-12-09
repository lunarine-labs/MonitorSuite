export const DASHBOARD_HTML = `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>Robin 远程守候</title>
  <style>
    :root{font-family:MiSans,"HarmonyOS Sans SC","Microsoft YaHei",sans-serif;color:#19202a;background:#f5f7fa}
    *{box-sizing:border-box}body{margin:0;min-height:100vh;background:radial-gradient(circle at 8% 0%,#dff4fb 0,transparent 34%),radial-gradient(circle at 92% 5%,#f8e4f0 0,transparent 32%),#f5f7fa}
    main{width:min(1120px,calc(100% - 32px));margin:auto;padding:56px 0 72px}.eyebrow{color:#4b82bc;font-size:12px;letter-spacing:.16em;font-weight:700}
    h1{font-size:clamp(34px,7vw,74px);line-height:1.05;letter-spacing:-.05em;margin:18px 0 16px}.lead{color:#66717e;font-size:16px;line-height:1.8;max-width:680px}
    .auth,.panel{background:rgba(255,255,255,.82);border:1px solid rgba(72,91,112,.1);border-radius:28px;padding:24px;backdrop-filter:blur(18px)}
    .auth{display:flex;gap:12px;margin:34px 0 22px}.auth input{flex:1;border:0;background:#eef3f7;border-radius:16px;padding:0 16px;font-size:14px;outline:none}.auth button{border:0;border-radius:16px;background:linear-gradient(120deg,#6c96c6,#d68db4);color:#fff;padding:14px 22px;font-weight:700}
    .grid{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}.panel{min-height:180px}.panel h2{font-size:18px;margin:0 0 20px}.device{padding:16px 0;border-top:1px solid #e7ebef}.device:first-of-type{border-top:0;padding-top:0}
    .row{display:flex;justify-content:space-between;gap:16px;align-items:center}.name{font-weight:700}.meta{font-size:13px;color:#7b8591;margin-top:7px;line-height:1.55}.dot{width:9px;height:9px;border-radius:50%;display:inline-block;margin-right:8px;background:#c7cdd4}.dot.online{background:#35c76f;box-shadow:0 0 0 7px #e7f8ed}.dot.offline{background:#ef6877;box-shadow:0 0 0 7px #fdebed}
    .event{padding:14px 0;border-top:1px solid #e7ebef}.event:first-of-type{border-top:0;padding-top:0}.event strong{display:block;font-size:14px}.event p{margin:6px 0 0;color:#727c88;font-size:13px;line-height:1.5}.empty{color:#89929d;font-size:14px;padding:14px 0}
    .hidden{display:none}.error{color:#c44d61;font-size:13px;margin-top:12px}.stamp{font-size:12px;color:#949ca6;margin-top:28px}
    @media(max-width:820px){main{padding-top:32px}.grid{grid-template-columns:1fr}.auth{flex-direction:column}.auth input{min-height:50px}.panel{min-height:auto}}
  </style>
</head>
<body><main>
  <div class="eyebrow">ROBIN REMOTE · STATUS</div>
  <h1>远处也能看见，<br>那盏灯还亮着。</h1>
  <p class="lead">这里只展示监控电脑、三套脚本与最近事件。令牌仅保存在当前浏览器会话，关闭页面后自动清除。</p>
  <section class="auth" id="auth"><input id="token" type="password" autocomplete="off" placeholder="输入 Robin App 令牌"><button id="connect">查看状态</button></section>
  <div id="error" class="error"></div>
  <section class="grid hidden" id="content">
    <article class="panel"><h2>监控电脑</h2><div id="devices"></div></article>
    <article class="panel"><h2>最近事件</h2><div id="events"></div></article>
    <article class="panel"><h2>远程操作回执</h2><div id="commands"></div></article>
  </section>
  <div class="stamp" id="stamp"></div>
</main>
<script>
const $=id=>document.getElementById(id);let timer;
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const when=v=>{const d=new Date(v);return Number.isNaN(d.getTime())?'未知':d.toLocaleString('zh-CN',{hour12:false})};
async function load(){const token=sessionStorage.getItem('robin-token')||$('token').value.trim();if(!token)return;
  try{const res=await fetch('/v1/status',{headers:{Authorization:'Bearer '+token}});if(!res.ok)throw new Error(res.status===401?'令牌不正确':'读取失败 '+res.status);const data=await res.json();sessionStorage.setItem('robin-token',token);$('content').classList.remove('hidden');$('auth').classList.add('hidden');$('error').textContent='';
    $('devices').innerHTML=data.devices.length?data.devices.map(d=>'<div class="device"><div class="row"><div class="name"><i class="dot '+(d.online?'online':'offline')+'"></i>'+esc(d.displayName)+'</div><span>'+esc(d.online?'在线':'失联')+'</span></div><div class="meta">最后心跳 '+when(d.lastSeenAt)+'<br>'+esc(d.summary||'等待状态数据')+'</div></div>').join(''):'<div class="empty">尚未收到电脑心跳</div>';
    $('events').innerHTML=data.events.length?data.events.slice(0,8).map(e=>'<div class="event"><strong>'+esc(e.title)+'</strong><p>'+esc(e.body||e.source)+'<br>'+when(e.occurredAt)+'</p></div>').join(''):'<div class="empty">暂时没有事件</div>';
    $('commands').innerHTML=data.commands.length?data.commands.slice(0,8).map(c=>'<div class="event"><strong>'+esc(c.actionLabel)+'</strong><p>'+esc(c.statusLabel)+(c.resultText?' · '+esc(c.resultText):'')+'<br>'+when(c.requestedAt)+'</p></div>').join(''):'<div class="empty">还没有远程操作</div>';
    $('stamp').textContent='最近刷新 '+new Date().toLocaleTimeString('zh-CN',{hour12:false});clearTimeout(timer);timer=setTimeout(load,15000);
  }catch(e){$('error').textContent=e.message||'连接失败';sessionStorage.removeItem('robin-token');$('auth').classList.remove('hidden');$('content').classList.add('hidden');}}
$('connect').onclick=load;$('token').onkeydown=e=>{if(e.key==='Enter')load()};if(sessionStorage.getItem('robin-token'))load();
</script></body></html>`;
