(() => {
'use strict';
const P=window.Panel;
const {api,icon,escape:esc,$,$$,toast,confirm}=P;
const tabs={runtime:'Web server',wordpress:'WordPress',apps:'Applications',security:'Security',backup:'Live backups'};
const names={private:'Private draft',static:'Static HTML',php:'PHP',wordpress:'WordPress',node:'Node.js',python:'Python',go:'Go'};
const appInfo={node:['server.js','Node.js','Listen on process.env.CCP_SOCKET. Bundle production dependencies in node_modules.'],
    python:['wsgi.py','Python','Export a WSGI callable named application. The service uses Gunicorn and installed Python packages.'],
    go:['app','Go','Provide a Linux binary for the host CPU. Listen on the Unix socket in CCP_SOCKET.']};
const link=(url,text,glyph='arrow-up-right')=>`<a class="dp-link" href="${esc(url)}">${esc(text)}${icon(glyph,14)}</a>`;
const badge=(label,on=false)=>`<span class="dp-badge ${on?'on':''}"><i></i>${esc(label)}</span>`;
const button=(key,text,symbol,enabled=true,primary=false)=>`<button type="button" class="btn ${primary?'primary':''}" data-op="${key}" ${enabled?'':'disabled'}>${icon(symbol,15)}${text}</button>`;
const option=(v,label,selected)=>`<option value="${esc(v)}" ${selected===v?'selected':''}>${esc(label)}</option>`;
const statusRow=(glyph,label,detail,actions)=>`<div class="dp-row"><span class="dp-symbol">${icon(glyph,18)}</span><div class="dp-body"><strong>${label}</strong><p>${detail}</p></div><div class="dp-actions">${actions}</div></div>`;
const banner=(message,kind='info')=>`<div class="dp-banner ${kind}" role="status">${icon(kind==='ok'?'circle-check':kind==='error'?'circle-alert':'info',17)}<div>${message}</div></div>`;
const section=(name,body)=>`<section class="surface dp-block"><h2>${name}</h2>${body}</section>`;
const stateText=s=>s?.enabled?names[s.mode]+(s.version?' '+s.version:''):s?.mode==='private'?'Private draft':'Disabled';

window.renderDeployments=async root=>{
    const params=new URLSearchParams(location.hash.split('?')[1]);
    let state=await api('deploy.status'),current=Number(params.get('site')),tab=params.get('tab');
    if(!Object.hasOwn(tabs,tab))tab='runtime';
    let site,busy=false,notice='';
    const updateURL=()=>history.replaceState(history.state,'','#deploy?tab='+tab+(site?'&site='+site.id:''));
    const enabled=()=>state.ready&&site?.enabled;
    const secure=()=>enabled()&&site.https&&site.expires*1000>Date.now();
    const store=(id,title)=>link('#apps?id='+id,title,'package');
    const sslLink=()=>link('#ssl'+(site?'?site='+site.id:''),'SSL Certificates');
    const versionSelect=()=>`<label>PHP-FPM version<select class="input" name="version" required>${state.versions.length?
        [...state.versions].sort().reverse().map(v=>option(v,'PHP '+v,site?.version)).join(''):'<option value="">No installed PHP-FPM detected</option>'}</select></label>`;
    const requirements=(items)=>`<ul class="dp-checks">${items.map(([ok,title,action])=>`<li class="${ok?'ok':''}">${icon(ok?'circle-check':'circle',16)}<span>${title}</span>${!ok&&action?action:''}</li>`).join('')}</ul>`;
    function siteBar(){
        return `<section class="surface dp-bar"><div class="dp-bar-site"><span class="dp-symbol">${icon('globe',19)}</span>
            <label>Website<select class="input" data-site aria-label="Select website" ${site?'':'disabled'}>${site?state.sites.map(s=>option(s.id,s.name,site.id)).join(''):'<option>No websites yet</option>'}</select></label></div>
            <div class="dp-lives"><span>Active runtime</span><strong>${!state.ready?'Unavailable':site?esc(stateText(site)):'—'}</strong></div>
            <div class="dp-lives"><span>Connection</span><strong>${!state.ready?'—':secure()?'HTTPS':site?.enabled?(site.https?'Check SSL':'HTTP'):'Offline'}</strong></div>
            <div class="dp-actions">${!site?link('#websites','Add site','plus'):''}${site&&state.ready&&!site.enabled?button('enable',site.mode==='private'?'Deploy HTTP':'Enable site','play',true,true):''}
            ${site?.enabled?link('http'+(site.https?'s':'')+'://'+site.name,'Visit site','external-link'):''}${button('refresh','Refresh','refresh-cw')}</div></section>`;
    }
    function runtime(){
        const mode=site?.mode||'private';
        return section('Website runtime',`<form data-form="runtime" class="stack dp-form">
            <div class="dp-grid"><label>Serve this website with<select class="input" name="mode">
            ${['static','php','wordpress',...Object.keys(appInfo)].map(k=>option(k,names[k]+(['static','php'].includes(k)?'':' · existing installation'),mode==='private'?'php':mode)).join('')}</select></label>
            <div data-version>${versionSelect()}</div></div>
            <p class="dp-hint">Nginx validates the new configuration before reloading. Each PHP site runs in its own PHP-FPM pool. Use the WordPress or Applications tab for a new installation.</p>
            <div class="row"><button type="submit" class="btn primary" ${enabled()?'':'disabled'}>${icon('check',16)}Apply runtime</button>${site?link('#files?path='+encodeURIComponent('sites/'+site.name),'Private folder','folder-open'):''}
            ${site?.mode==='php'?button('publish','Publish index.php','cloud-upload',enabled()):''}</div>
            ${site?.mode==='php'?'<p class="dp-hint">Publish only your reviewed index.php from the private folder. The existing entry point is backed up before replacement.</p>':''}</form>`)+
            section('Server software',
                statusRow('server','Nginx',site?.enabled?'This managed site is enabled.':'Install Nginx and enable the website to publish.',store('nginx','Nginx'))+
                statusRow('code','PHP-FPM',state.versions.length?'Detected '+esc(state.versions.join(', ')):'Choose the package for your Ubuntu release.',store('php-81','8.1 · Ubuntu 22.04')+store('php-83','8.3 · Ubuntu 24.04'))+
                statusRow('database','MySQL / MariaDB',state.mysql?'Local connection configured. Use Sync all to verify access.':'The Ubuntu installer can prepare a dedicated service account.',link('#databases?engine=mysql','Manage databases')+store('mariadb','MariaDB'))+
                statusRow('app-window','phpMyAdmin','Sign in separately with your database account.',state.adminUrl?link(state.adminUrl,'Open phpMyAdmin','external-link'):store('phpmyadmin','View package')));
    }
    function wordpress(){
        const checks=[[enabled(),'Enabled Nginx website',link('#websites','Websites')],[secure(),'Valid HTTPS certificate',sslLink()],
            [state.versions.length>0,'PHP-FPM, CLI and MySQL extension',link('#deploy?tab=runtime&site='+(site?.id||''),'PHP setup')],
            [state.wpDatabase,'Local MySQL socket and application users',link('#databases?engine=mysql','DB settings')]];
        if(site?.mode==='wordpress')return section('WordPress',statusRow('globe',esc(site.name),'WordPress is the selected runtime.',
            secure()?link('https://'+site.name+'/wp-admin/','Open WordPress admin','external-link'):sslLink()));
        const ready=checks.every(([ok])=>ok);
        return section('Install WordPress',`<div class="dp-split"><form data-form="wordpress" class="stack dp-form">
            <fieldset class="stack" ${ready?'':'disabled'}><label>Website title<input class="input" name="title" maxlength="120" value="${esc(site?.name||'')}" placeholder="My website" required></label>
            <div class="dp-grid"><label>Administrator<input class="input" name="admin" required placeholder="siteowner" pattern="[A-Za-z][A-Za-z0-9_.\\-]{2,39}" autocomplete="off"></label>
            <label>Admin email<input type="email" class="input" name="email" required maxlength="254" autocomplete="off" placeholder="owner@example.com"></label></div>
            <label>WordPress password<input type="password" class="input" name="password" required minlength="12" maxlength="128" autocomplete="new-password" placeholder="12–128 printable ASCII characters"></label>
            ${versionSelect()}<div><button class="btn primary">${icon('download',16)}Install WordPress</button></div></fieldset>
            </form><aside><h3>Before installation</h3>${requirements(checks)}
            <p class="dp-hint">Setup checks CLI and extensions, downloads WordPress from wordpress.org and creates a separate database and login. It keeps existing static files.</p></aside></div>`);
    }
    function apps(){
        return section('Deploy an application',`<form class="stack dp-form" data-form="application">
            <div class="dp-grid"><label>Application type<select class="input" name="mode">${Object.keys(appInfo).map(m=>option(m,appInfo[m][1],site?.mode)).join('')}</select></label>
            <label>Release ZIP · up to 32 MiB<input type="file" name="bundle" accept=".zip" class="input" required></label></div>
            <div data-entry class="dp-banner"></div>
            <p class="dp-hint">Upload a complete build you trust. The service runs under the site account. Nginx forwards requests through a private socket. Save a copy before replacing a release.</p>
            <div class="row"><button class="btn primary" ${enabled()?'':'disabled'}>${icon('cloud-upload',16)}Deploy application</button>${store('nodejs','Node.js')}</div>
            </form>`)+section('Package format',Object.values(appInfo).map(([file,title,help])=>statusRow('file-code',title,help,`<code>${file}</code>`)).join(''));
    }
    function security(){
        const p=state.protection;
        const waf=!!site?.waf;
        return section('Website protection',
            statusRow('lock','SSL certificate',secure()?'HTTPS is enabled. Expires '+esc(P.fmt(site.expires,{year:'numeric',month:'short',day:'numeric'}))+'.':'Verify public DNS and enable port 80 before requesting a certificate.',sslLink())+
            statusRow('shield-check','Auto SSL for new sites',state.autoSSL?'New websites request HTTPS once DNS is ready.':'Set up automatic issuance in SSL Certificates on managed Ubuntu.',
                badge(state.autoSSL?(state.autoTimer?'Enabled':'Check timer'):'Off',state.autoSSL&&state.autoTimer))+
            statusRow('clock','Automatic renewal',state.renewalFailed?'Check the renewal service and Nginx reload hook.':'Certbot checks eligible certificates twice daily.',
                badge(state.renewalFailed?'Renewal failed':state.renew?'Timer active':'Unconfirmed',state.renew&&!state.renewalFailed))+
            statusRow('shield','Web application firewall',waf?'ModSecurity rules enabled for this site.':p?.waf?'The server reports WAF prerequisites are available.':'Install the Nginx connector and the OWASP ruleset.',store('nginx-firewall','ModSecurity')+button('waf',waf?'Disable WAF':'Enable WAF','shield',enabled()&&(waf||p?.waf===true))))+
            section('Host protection',
                statusRow('network','UFW firewall','Only HTTP and HTTPS rules can be added. Existing SSH and panel rules stay in place.',
                    badge(p?.ufw||'Unavailable',p?.ufw==='active')+button('allowWeb',p?.web?'Web ports allowed':'Allow 80 & 443','globe',p?.ufw==='active'&&!p.web))+
                statusRow('shield-check','Fail2ban','Uses the jail configuration already installed on Ubuntu.',
                    badge(p?.fail2ban||'Unavailable',p?.fail2ban==='active')+store('fail2ban','Package')+
                    button(p?.fail2ban==='active'?'reloadFail2ban':'startFail2ban',p?.fail2ban==='active'?'Reload':'Start','refresh-cw',!!p&&['active','inactive'].includes(p.fail2ban))));
    }
    function backup(){
        const p=state.protection;
        return section('Live website and MariaDB backups',
            statusRow('clock','Daily schedule','Runs at 03:40 server time with up to five minutes of jitter. Keeps seven successful snapshots.',badge(p?.backupTimer?'Timer active':'Unconfirmed',p?.backupTimer))+
            statusRow('database-backup','Latest snapshot',p?.backupLast?esc(p.backupLast):'No completed live snapshot reported.',
                (p?.backupFailed?badge('Last job failed'):'')+button('backupNow',p?.backupRunning?'Running':'Back up now','cloud-upload',!!p&&!p.backupRunning,true))+
            statusRow('folder','Host storage','The server keeps live archives in <code>/var/backups/cloud-core-panel/</code>. Copy them to protected off-site storage. Archives and SQL dumps contain private data.',''))+
            section('Private panel data',statusRow('archive','Panel ZIP','Save settings, private drafts and SQLite files separately.',link('#backups','Panel backups')));
    }
    function draw(){
        site=state.sites.find(s=>s.id===current)||state.sites[0];
        updateURL();
        root.innerHTML=`<div class="stack dp-page"><nav class="cm-tabs" aria-label="Deployment tools">${Object.entries(tabs).map(([key,label])=>`<button data-tab="${key}" aria-pressed="${tab===key}">${label}</button>`).join('')}</nav>
        ${siteBar()}
        ${!state.managed?banner('Private mode. Live controls require the Cloud Core agent on Ubuntu. See <b>INSTALL-UBUNTU.md</b> in the panel package.'):
           state.ready&&site&&!site.enabled&&!['security','backup'].includes(tab)?banner('Enable the site above to configure a live runtime.') : ''}
        ${state.warnings.map(msg=>banner(esc(msg),'error')).join('')}
        <div class="dp-result" ${notice?'':'hidden'}>${notice}</div>
        ${({runtime,wordpress,apps,security,backup})[tab]()}</div>`;
        const form=$('form',root);
        if(form){
            form.onsubmit=e=>{e.preventDefault();submit(form.dataset.form,form)};
            const mode=form.elements.mode;
            if(mode){
                mode.onchange=()=>{
                    if(tab==='runtime'){
                        const usesPHP=['php','wordpress'].includes(mode.value);
                        $('[data-version]',root).hidden=!usesPHP;
                        form.elements.version.disabled=!usesPHP;
                        $('button[type=submit]',form).disabled=!enabled()||(usesPHP&&!state.versions.length);
                    }else{
                        const [file,,help]=appInfo[mode.value];
                        $('[data-entry]',root).innerHTML=icon('file-code',17)+`<div>Place <b>${file}</b> at the ZIP root. ${help}</div>`;
                    }
                };
                mode.onchange();
            }
        }
    }
    async function submit(op,form=null){
        if(busy)return;
        const data=form?new FormData(form):null;
        const action=op==='enable'?(site.mode==='private'?'create':'enable'):'';
        const name=site?.name||'';
        const prompts={
            enable:['Enable website?','Serve '+name+' on Nginx and reload the configuration. A new website starts with a separate public folder.'],
            runtime:['Switch live runtime?',name+' will use '+names[data?.get('mode')]+' '+(data?.get('version')||'')+'. This changes how the site serves requests.'],
            wordpress:['Install WordPress?', 'Download WordPress, create a new MySQL database with a local application user and switch '+name+' to the new installation.'],
            application:['Deploy this release?','Replace the application for '+name+', execute the uploaded build as the website user and switch Nginx to its service.'],
            publish:['Publish index.php?','Execute the PHP draft at '+name+'. Review it in File Manager first. The panel saves one previous copy.'],
            waf:[site?.waf?'Disable WAF?':'Enable WAF?','Update ModSecurity for '+name+' and reload Nginx. Test legitimate traffic after the change.'],
            allowWeb:['Allow web traffic?', 'Allow incoming TCP traffic on ports 80 and 443 for this host.'],
            startFail2ban:['Start Fail2ban?','Existing jail settings may block clients. Confirm that you have administrative access.'],
            reloadFail2ban:['Reload Fail2ban?', 'Apply the host’s current jail configuration.'],
            backupNow:['Start a live backup?', 'Back up all registered website roots and local MariaDB schemas on the server. The newest seven successful copies are kept.']
        };
        if(prompts[op]&&!await confirm(...prompts[op]))return;
        if(!root.isConnected)return;
        busy=true;
        const result=$('.dp-result',root),body=$('.dp-page',root);
        result.hidden=false;result.innerHTML=banner('Checking the server. Keep this page open…');
        body.inert=true;
        let done=false;
        try{
            const payload={id:site?.id,confirm:true};
            let reply;
            if(op==='enable')reply=await api('hosting.site',{id:site.id,command:action});
            else if(op==='runtime')reply=await api('deploy.apply',{...payload,...Object.fromEntries(data)});
            else if(op==='wordpress'){
                reply=await api('deploy.wordpress',{...payload,...Object.fromEntries(data)});
                form.reset();
            }else if(op==='application'){
                data.set('id',site.id);data.set('confirm','yes');
                reply=await api('deploy.application',data);
            }else if(op==='publish')reply=await api('deploy.publish',payload);
            else if(op==='waf')reply=await api('deploy.waf',{...payload,enabled:!site.waf});
            else if(op!=='refresh')reply=await api('deploy.protect',{op,confirm:true});
            done=true;
            notice=op==='refresh'?'':banner(reply?.warning?esc(reply.warning):op==='backupNow'?'Backup requested. Refresh to check the scheduled job.':
                op==='wordpress'?'WordPress installed. '+link(reply.adminUrl,'Open admin','external-link'):'Server change completed.',reply?.warning?'info':'ok');
            state=await api('deploy.status');
            if(root.isConnected)draw();
        }catch(e){
            if(form?.elements.password)form.elements.password.value='';
            result.innerHTML=banner(esc((done?'The request completed. Refresh before repeating it. ':'')+e.message),'error');
            result.scrollIntoView({block:'nearest'});
        }finally{
            busy=false;body.inert=false;
        }
    }
    root.onclick=e=>{
        const b=e.target.closest('button');
        if(!b||busy)return;
        if(b.dataset.tab){tab=b.dataset.tab;notice='';draw()}
        if(b.dataset.op)submit(b.dataset.op);
    };
    root.onchange=e=>{
        if(e.target.matches('[data-site]')){current=Number(e.target.value);notice='';draw()}
    };
    draw();
};
})();
