(() => {
'use strict';
const P=window.Panel;
const {api,escape:esc,icon,modal,toast,fmt,when,$}=P;
const agreement=`<label><input type="checkbox" name="agree" required> I agree to the current <a href="https://letsencrypt.org/repository/" target="_blank" rel="noopener noreferrer">Let's Encrypt Subscriber Agreement</a>.</label>`;
const emailField=email=>`<label>Contact email<input class="input" type="email" name="email" value="${esc(email||'')}" placeholder="admin@example.org" maxlength="254" autocomplete="email" required></label>`;
const badge=(title,good=false,warn=false)=>`<span class="tag ${warn?'ccp-ssl-warn':good?'green':''}">${esc(title)}</span>`;
const autoOptions=(settings,site)=>`<div class="ccp-ssl-options">
    ${!site||!site.domain.startsWith('www.')?`<label><input type="checkbox" name="www" ${settings.www||site?.www?'checked':''} ${site?.www?'disabled':''}> ${site?.www?'Keep the installed www alias':'Include www when its DNS points here'}</label>`:''}
    <label><input type="checkbox" name="force" ${settings.force?'checked':''}> Force HTTPS after issuance</label>
    <small>Redirect HTTP visitors to the primary domain over HTTPS. Certificate validation still uses port 80.</small>
</div>`;

function sslForm(root,title,body,button,save){
    const dialog=modal(title,`<form class="stack ccp-ssl-form">
        ${body}
        <div class="inline-error" role="alert" hidden></div>
        <div class="form-actions"><button type="button" class="btn">Cancel</button>
            <button type="submit" class="btn primary">${esc(button)}</button></div>
    </form>`);
    const form=$('form',dialog), submit=$('[type=submit]',form), cancel=$('[type=button]',form);
    cancel.onclick=()=>dialog.close();
    form.onsubmit=async e=>{
        e.preventDefault();
        if(submit.disabled)return;
        const error=$('[role=alert]',form);
        submit.disabled=true;
        error.hidden=true;
        submit.textContent='Working…';
        cancel.textContent='Close';
        try{
            const message=await save(form.elements);
            dialog.close();
            toast(message);
            if(root.isConnected)P.route();
        }catch(err){
            if(!dialog.open)return P.onError(err);
            error.textContent=err.message;
            error.hidden=false;
            submit.textContent=button;
            submit.disabled=false;
            cancel.textContent='Cancel';
        }
    };
    return form;
}

function requestCertificate(root,site,{timer,settings}){
    const title=site.https?'Check & renew':'Issue certificate';
    sslForm(root,title,`<p class="ccp-ssl-name">${esc(site.domain)}</p>
        <p class="quiet">This manual request uses Certbot to validate the site over HTTP on port 80. Public DNS must point here. Successful issuance updates the live Nginx site.</p>
        ${timer?'':'<p class="inline-error">Automatic renewal is unconfirmed. Check cloud-core-renew.timer and the Nginx reload hook on Ubuntu.</p>'}
        ${emailField(settings.email)}
        ${agreement}
        <label><input type="checkbox" name="confirm" required> I control this domain and authorize the live certificate and Nginx changes.</label>`,
        title,async f=>{
            const reply=await api('ssl.issue',{id:site.id,email:f.email.value.trim(),confirm:f.confirm.checked,agree:f.agree.checked});
            return reply.https?'HTTPS configured for '+site.domain:'Request complete. Check certificate status.';
        });
}

function configure(root,settings){
    const title=settings.enabled?'Auto SSL settings':'Set up Auto SSL';
    const form=sslForm(root,title,`
        <p class="quiet">New sites will request a free Let's Encrypt certificate after DNS verification. You can opt out when adding a site. Existing sites keep their current settings.</p>
        ${emailField(settings.email)}
        ${autoOptions(settings)}
        <div class="stack" data-consent>
            ${agreement}
            <label><input type="checkbox" name="confirm" required> I control the domains I enroll and authorize automatic Nginx deployment, certificate issuance and renewal.</label>
        </div>`,settings.enabled?'Save defaults':'Enable Auto SSL',async f=>{
            await api('ssl.configure',{enabled:true,email:f.email.value.trim(),www:f.www.checked,force:f.force.checked,
                agree:f.agree.checked,confirm:f.confirm.checked});
            return settings.enabled?'Auto SSL defaults saved':'Auto SSL enabled for new websites';
        });
    const update=()=>{
        const needed=!settings.enabled||form.elements.email.value.trim()!==settings.email;
        $('[data-consent]',form).hidden=!needed;
        for(const field of [form.elements.agree,form.elements.confirm]){
            field.required=needed;
            if(!needed)field.checked=false;
        }
    };
    form.elements.email.oninput=update;
    update();
}

function queue(root,site,settings){
    const defaults=site.job||(site.https?site:settings);
    sslForm(root,'Auto SSL for '+site.domain,`
        <p class="quiet">${site.enabled?'The panel checks DNS before updating this Nginx site.':'When DNS points here, the panel will create a public Nginx placeholder. Your draft files stay private.'} Failed attempts are retried automatically.</p>
        ${autoOptions(defaults,site)}
        <p class="quiet">Queue this request only for domains you control.</p>`,'Queue Auto SSL',async f=>{
            await api('ssl.queue',{id:site.id,www:!!f.www?.checked,force:f.force.checked});
            return 'Auto SSL queued for '+site.domain;
        });
}

function jobInfo(job){
    if(!job)return '<span class="quiet">Off</span>';
    const label=({queued:'Queued',running:'Running',retry:'Retry pending',issued:'Issued',paused:'Paused'})[job.state];
    const next=job.state==='retry'&&job.next>0?'Next check '+when(job.next):'';
    return `${badge(label||'Check status',job.state==='issued',job.state==='retry')}
        ${job.message?`<small>${esc(job.message)}</small>`:''}
        ${next?`<small>${esc(next)}</small>`:''}`;
}

window.renderSSL=async root=>{
    const status=await api('ssl.status');
    const {sites,ready,timer,warning,managed,autoTimer,renewalFailed,settings,alerts=[]}=status;
    const auto=managed&&settings.enabled;
    const date=t=>fmt(t,{day:'numeric',month:'short',year:'numeric'});
    const now=Date.now()/1000;
    const row=(s,i)=>{
        const expired=s.expires && s.expires<=now;
        const state=!s.managed?(ready?'Private':'Unverified'):!s.enabled?'Site disabled':
            !s.https?'HTTP only':expired?'Expired':s.expires?'HTTPS':'Check expiry';
        const days=s.expires?Math.ceil((s.expires-now)/86400):null;
        const running=s.job?.state==='running';
        const canQueue=auto&&(!s.managed||s.enabled)&&!running;
        const canIssue=s.enabled&&ready&&!running;
        const canPause=managed&&['queued','retry'].includes(s.job?.state);
        const queueTitle=({retry:'Retry now',paused:'Resume',queued:'Edit request',issued:'Edit Auto SSL'})[s.job?.state]||'Set up Auto SSL';
        return `<tr data-index="${i}"><td><b>${esc(s.domain)}</b>${s.www?`<small>www.${esc(s.domain)}</small>`:''}</td>
            <td>${badge(state,state==='HTTPS',!!expired)}${s.force?'<small>Force HTTPS</small>':''}</td>
            <td>${days===null?'-':`${esc(date(s.expires))}<small class="${days<15?'ccp-ssl-expiring':''}">${expired?'Expired':days+' day'+(days===1?'':'s')+' remaining'}</small>`}</td>
            <td class="ccp-ssl-job">${jobInfo(s.job)}</td>
            <td><div class="row">
                ${canQueue?`<button class="btn outline" data-action="queue">${queueTitle}</button>`:''}
                ${canPause?'<button class="btn" data-action="pause">Pause</button>':''}
                ${canIssue?`<button class="btn ${!s.https&&!auto?'primary':''}" data-action="manual">${s.https?'Check &amp; renew':'Issue certificate'}</button>`:''}
                ${!canIssue&&!canQueue?`<a class="btn" href="#websites">${s.managed&&!s.enabled?'Manage website':'View websites'}</a>`:''}
            </div></td></tr>`;
    };
    const caption=auto?'New sites request certificates after DNS verification. You can opt out when creating a site.':
        managed?'Set a contact email and accept the subscriber agreement once to protect new sites automatically.':
        'New websites stay private here. Connect a managed Ubuntu server to deploy them and issue certificates.';
    root.innerHTML=`<div class="stack ccp-ssl">
        <section class="surface pad stack">
            <div class="block-top">
                <h2>${icon('shield-check')}Let's Encrypt ${badge(auto?'Auto SSL on':'Auto SSL off',auto)}</h2>
                <div class="row">
                    <a href="#websites" class="btn outline">${icon('globe',16)}Websites</a>
                    ${auto?'<button class="btn" data-disable>Turn off</button>':''}
                    ${managed?`<button class="btn primary" data-settings>${icon('settings',16)}${auto?'Auto SSL settings':'Set up Auto SSL'}</button>`:''}
                </div>
            </div>
            <p class="quiet">${caption}</p>
            ${auto?`<div class="ccp-ssl-defaults"><span>${esc(settings.email)}</span><span>Include www ${settings.www?'when available':'off'}</span><span>Force HTTPS ${settings.force?'on':'off'}</span></div>`:''}
            <div class="row">
                ${badge(ready?'Certbot ready':'Certbot setup required',ready)}
                ${badge(autoTimer?'Auto SSL timer active':'Auto SSL timer unconfirmed',autoTimer,auto&&!autoTimer)}
                ${badge(renewalFailed?'Renewal failed':timer?'Renewal timer active':'Renewal timer unconfirmed',timer,renewalFailed||managed&&!timer)}
            </div>
            ${managed&&warning&&!alerts.includes(warning)?`<p class="quiet">${esc(warning)}</p>`:''}
            ${alerts.length?`<div class="inline-error ccp-ssl-alerts" role="alert">${alerts.map(m=>`<div>${esc(m)}</div>`).join('')}</div>`:''}
            <details ${ready?'':'open'}><summary>SSL setup guide</summary>
                <ol>
                    <li>On managed Ubuntu, install Certbot and enable cloud-core-autossl.timer and cloud-core-renew.timer with the Nginx reload hook.</li>
                    <li>Point public A and AAAA records here. Include a www record for the alias. Allow HTTP on port 80 for validation and HTTPS on port 443 for visitors.</li>
                    <li>Set up Auto SSL here, then add a site in <a href="#websites">Websites</a>. The panel creates a public Nginx placeholder after the DNS check. Publish your files separately.</li>
                    <li>For existing sites, select Set up Auto SSL below. To issue manually, first enable the managed Nginx site. The renewal timer checks eligible certificates twice a day.</li>
                </ol>
            </details>
        </section>
        <section class="surface">
            <div class="block-top pad"><h2>Certificates <span class="tag">${sites.length} website${sites.length===1?'':'s'}</span></h2>
                <div class="row"><input type="search" class="input" placeholder="Search domains" aria-label="Search domains">
                    <button class="btn" data-refresh>${icon('refresh-cw',15)}Refresh</button></div></div>
            <div class="ccp-ssl-results"></div>
        </section>
    </div>`;
    const search=$('input[type=search]',root), target=$('.ccp-ssl-results',root);
    const requested=new URLSearchParams(location.hash.split('?')[1]).get('site');
    search.value=sites.find(s=>String(s.id)===requested)?.domain||'';
    function refresh(){
        const query=search.value.toLowerCase().trim();
        const rows=sites.map((s,i)=>s.domain.includes(query)||s.www&&('www.'+s.domain).includes(query)?row(s,i):'').join('');
        target.innerHTML=rows?`<div class="sheet-wrap"><table class="sheet">
            <thead><tr><th>Domain</th><th>Site status</th><th>Expires</th><th>Auto SSL</th><th>Action</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`:
            `<div class="empty">${icon('globe',25)}${query?'No matching domain.':'Add a website to begin.'}</div>`;
    }
    search.oninput=refresh;
    $('[data-refresh]',root).onclick=()=>P.route();
    if(managed)$('[data-settings]',root).onclick=()=>configure(root,settings);
    if(auto)$('[data-disable]',root).onclick=()=>sslForm(root,'Turn off Auto SSL?',
        '<p>New sites will stay private. Pending requests will pause until you resume each one. Running requests may finish. Existing certificates and scheduled renewal stay in place.</p>',
        'Turn off Auto SSL',async()=>{
            await api('ssl.configure',{enabled:false,email:settings.email,www:settings.www,force:settings.force,agree:false,confirm:true});
            return 'Auto SSL turned off';
        });
    target.onclick=e=>{
        const button=e.target.closest('[data-action]');
        if(!button)return;
        const site=sites[Number(button.closest('tr').dataset.index)];
        switch(button.dataset.action){
            case 'manual':return requestCertificate(root,site,status);
            case 'queue':return queue(root,site,settings);
            case 'pause':return sslForm(root,'Pause Auto SSL?',`<p>Pause further attempts for <b>${esc(site.domain)}</b>? Existing HTTPS and scheduled renewals stay in place.</p>`,
                'Pause attempts',async()=>{
                    await api('ssl.pause',{id:site.id});
                    return 'Auto SSL paused for '+site.domain;
                });
        }
    };
    refresh();
};
})();
