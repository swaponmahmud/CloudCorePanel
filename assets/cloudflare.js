(() => {
'use strict';
const P=window.Panel;
const {boot,escape:esc,icon,api,modal,$,$$}=P;
const dashboard=`<a class="btn" href="https://dash.cloudflare.com/" target="_blank" rel="noopener noreferrer">Cloudflare dashboard ${icon('external-link',15)}</a>`;
const guide=`<div class="cf-steps">
    <div><span class="mini-symbol">1</span><div><b>Select one account and zone</b><p class="quiet">Set <code>CCP_CF_ACCOUNT_ID</code>, <code>CCP_CF_ZONE_ID</code> and <code>CCP_CF_API_TOKEN</code> in the PHP service environment. Enable PHP cURL, restart the service and refresh here.</p></div></div>
    <div><span class="mini-symbol">2</span><div><b>Start with read access</b><p class="quiet">Grant Zone Read, DNS Read and Cloudflare Tunnel Read for the selected resources. To change records or create tunnels, grant the required Edit permission and set <code>CCP_CF_WRITE=1</code>.</p></div></div>
    <div><span class="mini-symbol">3</span><div><b>Connect the website</b><p class="quiet">Create a tunnel here, then install its connector on the website host from the Cloudflare dashboard. Keep the connector token on that server. Keep this panel private.</p></div></div>
</div>`;
function offline(root,state,error){
    root.innerHTML=`<div class="stack cf-panel"><section class="surface pad stack">
        <div class="row cf-hero"><img src="assets/cloud.svg" width="104" alt=""><div>
        <h2>Connect to Cloudflare</h2><p class="quiet">Manage DNS and monitor tunnels for your website.</p></div>
        <span class="tag">${boot.auth?'Disconnected':'Preview'}</span></div>
        ${error?`<p class="inline-error" role="alert">${esc(error)}</p>`:''}
        ${state?.missing?.length?`<p class="cf-note">Missing or invalid settings · ${esc(state.missing.join(', '))}</p>`:''}
        ${guide}<div class="row"><button class="btn primary" data-check>${icon(boot.auth?'refresh-cw':'user-plus',15)}${boot.auth?'Check connection':'Set up administrator'}</button>${dashboard}
        <a class="btn" href="#websites">Websites</a></div>
    </section><p class="quiet">The local DNS Manager stores zone files separately. Connecting does not publish them.</p></div>`;
    $('[data-check]',root).onclick=()=>boot.auth?P.route():P.setup();
}

function submitDialog(title,fields,label,collect,confirmText,save){
    const box=modal(title,`<form class="stack cf-form">
        ${fields}<p class="inline-error" role="alert" hidden></p>
        <div class="form-actions"><button type="button" class="btn cancel">Cancel</button><button class="btn primary">${esc(label)}</button></div>
    </form>`);
    const form=$('form',box),submit=$('.primary',form),err=$('.inline-error',form);
    $('.cancel',box).onclick=()=>box.close();
    form.onsubmit=async ev=>{
        ev.preventDefault();
        if(submit.disabled)return;
        err.hidden=true;
        submit.disabled=true;
        try{
            const data=collect(form);
            if(!await P.confirm(title,confirmText(data))||!box.open)return;
            await save(data);
            box.close();
        }catch(e){err.textContent=e.message;err.hidden=false;}
        finally{submit.disabled=false;}
    };
    return form;
}

function editRecord(zone,row,save){
    const type=row?.type||'A';
    const form=submitDialog(row?'Edit live DNS record':'Add live DNS record',`
        <label>Record type<select class="input" name="type" ${row?'disabled':''}>${['A','AAAA','CNAME','MX','TXT'].map(t=>`<option ${t===type?'selected':''}>${t}</option>`).join('')}</select></label>
        <label>Full hostname or @<input class="input" required maxlength="253" name="name" value="${esc(row?.name)}" placeholder="www.${esc(zone)}" ${row?'readonly':''}></label>
        <label>Content<input class="input" required maxlength="2048" name="content" value="${esc(row?.content)}"></label>
        <label data-mx>MX priority<input class="input" type="number" min="0" max="65535" name="priority" value="${esc(row?.priority??10)}" required></label>
        <label data-proxy><input type="checkbox" name="proxied" ${row?.proxied?'checked':''}> Proxy traffic through Cloudflare</label>
        <label>TTL in seconds <span class="quiet">(1 for automatic)</span><input class="input" name="ttl" type="number" min="1" max="86400" required value="${esc(row?.ttl??1)}"></label>`,
        row?'Review update':'Review record',f=>{
            const d=Object.fromEntries(new FormData(f));
            if(row)Object.assign(d,{type:row.type,id:row.id,modified_on:row.modified_on});
            d.proxied=f.elements.proxied.checked;
            if(d.proxied)d.ttl=1;
            return d;
        },d=>`${row?'Update':'Publish'} ${d.type} for ${d.name==='@'?zone:d.name} on Cloudflare? This changes live DNS.${d.proxied?' Cloudflare will proxy this hostname.':''}`,save);
    function sync(){
        const t=form.elements.type.value,proxy=['A','AAAA','CNAME'].includes(t);
        $('[data-mx]',form).hidden=t!=='MX';
        form.elements.priority.disabled=t!=='MX';
        $('[data-proxy]',form).hidden=!proxy;
        if(!proxy)form.elements.proxied.checked=false;
        form.elements.ttl.disabled=form.elements.proxied.checked;
        if(form.elements.ttl.disabled)form.elements.ttl.value='1';
        form.elements.content.placeholder={A:'192.0.2.10',AAAA:'2001:db8::1',CNAME:'origin.'+zone,MX:'mail.'+zone,TXT:'Verification text'}[t];
    }
    form.elements.type.onchange=sync;
    form.elements.proxied.onchange=sync;
    sync();
}

function newTunnel(zone,save){
    const f=submitDialog('Create Cloudflare tunnel',`
        <label>Tunnel name<input name="name" class="input" required maxlength="63" pattern="[A-Za-z][A-Za-z0-9_\\-]{2,62}" placeholder="office-web"></label>
        <label><input type="checkbox" name="route"> Publish a website on this tunnel</label>
        <label hidden data-host>Unused hostname<input class="input" maxlength="253" name="hostname" placeholder="www.${esc(zone)}" required disabled></label>
        <p class="cf-note" data-note hidden>After you connect the tunnel, visitors can reach the website on <code>http://127.0.0.1:80</code> of the connector host. Verify that it serves only public content for this hostname.</p>
        <p class="quiet">Finish the connector installation in Cloudflare. This panel never displays the connector token.</p>`,
        'Review tunnel',form=>Object.fromEntries(new FormData(form)),
        d=>d.hostname?`Create ${d.name} with a public route for ${d.hostname} to the connector’s port 80 and add its proxied CNAME?`:`Create the remote tunnel ${d.name} without a public route?`,save);
    f.elements.route.onchange=()=>{
        const off=!f.elements.route.checked;
        $('[data-host]',f).hidden=$('[data-note]',f).hidden=f.elements.hostname.disabled=off;
        if(!off)f.elements.hostname.focus();
    };
}

window.renderCloudflare=async function(root){
    if(!boot.auth)return offline(root);
    let state;
    try{state=await api('cloudflare.status');}catch(e){return offline(root,null,e.message);}
    if(!state.configured)return offline(root,state);
    const zone=state.zone.name,write=state.write && state.zone.status==='active';
    function section(dns){
        return `<section class="surface" data-card="${dns?'dns':'tunnels'}">
            <div class="block-top sheet-tools"><h2>${icon(dns?'network':'cloud',18)}${dns?'Cloudflare DNS':'Account tunnels'}</h2>
                <div class="row"><button class="btn" data-reload aria-label="Refresh ${dns?'DNS':'tunnels'}">${icon('refresh-cw',15)}</button>
                ${write?`<button class="btn primary" data-add>${icon('plus',15)}${dns?'Add record':'New tunnel'}</button>`:''}</div>
            </div>
            ${dns?`<form class="row cf-search"><input class="input" name="search" type="search" aria-label="Search DNS names" placeholder="Filter by hostname" maxlength="253"><button class="btn">Search</button></form>`:''}
            <div data-results></div>
        </section>`;
    }
    root.innerHTML=`<div class="stack cf-panel">
        <section class="surface pad stack">
            <div class="row cf-hero"><img src="assets/cloud.svg" width="90" alt=""><div><h2>${esc(zone)}</h2>
            <p class="quiet">Zone ${esc(state.zone.status)} · ${write?'Live changes enabled':'Read only'}</p></div>${dashboard}</div>
            <details><summary>Connection and permissions</summary>${guide}</details>
        </section>
        <p data-notice hidden role="status"></p>
        ${section(false)}${section(true)}
        <p class="quiet">Local zone files in <a href="#dns">DNS Manager</a> are separate from these records.</p>
    </div>`;
    const notice=$('[data-notice]',root);
    function showNotice(text,bad=false){
        notice.className=bad?'inline-error':'cf-note';
        notice.textContent=text;
        notice.hidden=false;
        notice.scrollIntoView({block:'nearest'});
    }
    const cards={};
    function attach(kind){
        const dns=kind==='dns',card=$(`[data-card="${kind}"]`,root),body=$('[data-results]',card);
        let page=1,search='',request=0;
        async function save(data){
            const action=dns?(data.id?'edit':'create'):'tunnel';
            const result=await api('cloudflare.'+action,{...data,confirm:true,zone});
            if(result.warning)showNotice(result.warning,true);
            else if(dns)P.toast(result.type+' record saved for '+result.name);
            else showNotice('Created '+result.name+(result.hostname?' with a route for '+result.hostname:'')+'. Install the connector from the Cloudflare dashboard to activate it.');
            if(!dns && (result.hostname || result.warning))cards.dns();
            load();
        }
        async function load(){
            const seq=++request;
            body.innerHTML=`<div class="loading">${icon('loader-circle',19)}Loading</div>`;
            try{
                const d=await api('cloudflare.'+kind,{zone,page,search});
                if(seq!==request)return;
                const columns=dns?['Type','Name','Content','Proxy','TTL','']:['Name','Status','Managed by','Tunnel ID'];
                const rows=d.items.map((r,i)=>dns?
                    `<tr><td><span class="tag">${esc(r.type)}</span></td><td class="cf-value">${esc(r.name)}</td>
                    <td class="cf-value">${r.type==='MX'?esc(r.priority)+' ':''}${esc(r.content)}</td>
                    <td>${r.proxied?'<span class="tag cf-orange">Proxied</span>':'DNS only'}</td><td>${r.ttl===1?'Auto':esc(r.ttl)}</td>
                    <td>${write&&r.editable?`<button class="btn" data-edit="${i}">${icon('pencil',14)} Edit</button>`:''}</td></tr>`:
                    `<tr><td><b>${esc(r.name)}</b></td><td><span class="tag ${r.status==='healthy'?'green':''}">${esc(r.status)}</span></td>
                    <td>${r.remote_config?'Cloudflare':'Local'}</td><td><code>${esc(r.id)}</code></td></tr>`).join('');
                body.innerHTML=(rows?`<div class="sheet-wrap"><table class="sheet"><thead><tr>${columns.map(c=>`<th>${c}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`:
                    `<div class="empty">${dns?'No matching DNS records.':'No tunnels on this page.'}</div>`)+
                    `<div class="row cf-pages"><span class="quiet">Page ${page}${d.total==null?'':' · '+esc(d.total)+' total'}</span>
                     <button class="btn" data-prev ${page===1?'disabled':''}>Previous</button>
                     <button class="btn" data-next ${!d.more?'disabled':''}>Next</button></div>`;
                $('[data-prev]',body).onclick=()=>{page--;load();};
                $('[data-next]',body).onclick=()=>{page++;load();};
                $$('[data-edit]',body).forEach(b=>b.onclick=()=>editRecord(zone,d.items[+b.dataset.edit],save));
            }catch(e){if(seq===request)body.innerHTML=`<p class="inline-error" role="alert">${esc(e.message)}</p>`;}
        }
        $('[data-reload]',card).onclick=load;
        if(write)$('[data-add]',card).onclick=()=>dns?editRecord(zone,null,save):newTunnel(zone,save);
        if(dns)$('form',card).onsubmit=e=>{e.preventDefault();page=1;search=e.target.elements.search.value;load();};
        cards[kind]=load;
    }
    attach('dns');attach('tunnels');
    await Promise.all([cards.dns(),cards.tunnels()]);
};
})();
