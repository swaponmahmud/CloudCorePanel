(() => {
'use strict';
const P=window.Panel;
const {api,escape:esc,$,icon,modal,toast}=P;
const actions={create:'Create mailbox',reset:'Reset password',resume:'Restore login',suspend:'Suspend login'};

function change(root,email,op) {
    const suspend=op==='suspend';
    const info={
        create:'This address will accept mail on the configured server. Sign in with the full address.',
        reset:'The previous password will stop working. Dovecot will be asked to disconnect active sessions.',
        suspend:'This removes the login password and requests disconnection of Dovecot sessions. Incoming delivery continues. Restoring login requires a new password.',
        resume:'This will enable new sign-ins with the password you choose.'
    };
    const dialog=modal(actions[op],`<form class="stack">
        <b class="ccp-mail-address">${esc(email)}</b>
        <p class="quiet">${info[op]}</p>
        ${suspend?'':`<label>New password<input name="password" type="password" class="input" autocomplete="new-password" minlength="12" maxlength="128" required></label>
            <label>Repeat password<input name="repeat" type="password" class="input" autocomplete="new-password" maxlength="128" required></label>
            <small>Use 12–128 bytes. Keep a copy in your password manager.</small>`}
        <label><input type="checkbox" required> Apply this change on the live mail server</label>
        <div class="inline-error" role="alert" hidden></div>
        <div class="form-actions"><button type="button" class="btn">Cancel</button><button type="submit" class="btn primary">${actions[op]}</button></div>
    </form>`);
    $('button[type=button]', $('form',dialog)).onclick=()=>dialog.close();
    $('form',dialog).onsubmit=async e=>{
        e.preventDefault();
        const form=e.currentTarget, submit=$('[type=submit]',form), error=$('.inline-error',form);
        if(submit.disabled)return;
        submit.disabled=true;
        error.hidden=true;
        try {
            const data={email,confirm:true};
            if(!suspend) {
                if(form.elements.password.value!==form.elements.repeat.value)throw Error('The passwords do not match.');
                data.password=form.elements.password.value;
            }
            const result=await api('mail.'+op,data);
            form.reset();
            dialog.close();
            toast(result.warning||'Mailbox updated.',result.warning?'error':'success');
            if(root.isConnected)P.route();
        }catch(err) {
            error.textContent=err.message;
            error.hidden=false;
            submit.disabled=false;
        }
    };
}

window.renderMail=async root=>{
    const {ready,accounts,inventory,warning,domains}=await api('mail.status');
    const live=new Map(accounts.map(a=>[a.email,a.enabled]));
    const entries=new Set(inventory), allowed=new Set(domains);
    const names=Array.from(new Set([...live.keys(),...inventory])).sort();
    root.innerHTML=`<div class="stack ccp-mail">
        <section class="surface pad stack">
            <div class="block-top">
                <h2>${icon('mail')}Postfix &amp; Dovecot <span class="tag ${ready?'green':''}">${ready?'Connected':'Setup required'}</span></h2>
                <a class="btn outline" href="#emails">${icon('plus',15)}Add address to inventory</a>
            </div>
            <p class="quiet">${esc(warning||'Provision addresses from Email Accounts here. Archiving an inventory record leaves the live mailbox and its login unchanged.')}</p>
            ${ready?`<div class="row"><b>Accepted domains</b>${domains.map(d=>`<span class="tag">${esc(d)}</span>`).join('')}</div>`:''}
            <details ${ready?'':'open'}><summary>Server setup and delivery checks</summary>
                <ol>
                    <li>Follow <b>MAIL.md</b> in the project to connect the managed Ubuntu agent to Postfix and Dovecot 2.3.</li>
                    <li>Configure TLS, Postfix virtual domains and Dovecot delivery. Check MX, SPF, DKIM, DMARC and reverse DNS with your DNS providers.</li>
                    <li>Add a website and email address in the inventory. Return here to set a mailbox password and test IMAP and SMTP.</li>
                </ol>
                <div class="row"><a href="#websites">Websites</a><a href="#dns">DNS Manager</a><a href="#services">System Services</a></div>
            </details>
        </section>
        <section class="surface">
            <div class="block-top pad">
                <h2>Mailboxes <span class="tag">${ready?accounts.length+' on server':inventory.length+' in inventory'}</span></h2>
                <input class="input" type="search" placeholder="Search addresses" aria-label="Search mailboxes">
            </div>
            <div class="ccp-mail-results"></div>
        </section>
    </div>`;

    const search=$('input[type=search]',root), target=$('.ccp-mail-results',root);
    let offset=0;
    function renderRows(){
        const query=search.value.trim().toLowerCase();
        const filtered=names.filter(n=>n.includes(query));
        if(!filtered.length){
            target.innerHTML=`<div class="empty">${icon('mail',25)}${query?'No matching address.':'Start by adding an address in Email Accounts.'}</div>`;
            return;
        }
        const rows=filtered.slice(offset,offset+25).map(email=>{
            const enabled=live.get(email);
            const [local,domain]=email.split('@');
            const ok=allowed.has(domain);
            const status=!ready?'Unverified':enabled===undefined?'Inventory only':enabled?'Login enabled':'Login suspended';
            const button=op=>`<button class="btn ${op==='create'?'primary':''}" data-op="${op}" data-email="${esc(email)}">${actions[op]}</button>`;
            let controls='';
            if(ready){
                if(!ok)controls='<small>Domain outside Postfix list</small>';
                else if(enabled===undefined)controls=local.includes('+')?'<small>Use a base address without + tags</small>':button('create');
                else controls=button(enabled?'reset':'resume');
                if(enabled)controls+=button('suspend');
            }
            return `<tr><td><b>${esc(email)}</b>${entries.has(email)?'':'<br><small>Outside active inventory</small>'}</td>
                <td><span class="tag ${enabled?'green':''}">${status}</span></td><td><div class="row">${controls||'—'}</div></td></tr>`;
        });
        target.innerHTML=`<div class="sheet-wrap"><table class="sheet"><thead><tr><th>Address</th><th>Mailbox status</th><th>Server actions</th></tr></thead>
            <tbody>${rows.join('')}</tbody></table></div>${filtered.length>25?`<div class="row pad">
            <button class="btn" data-step="-25" ${offset===0?'disabled':''}>Previous</button>
            <small>${offset+1}–${offset+rows.length} of ${filtered.length}</small>
            <button class="btn" data-step="25" ${offset+rows.length>=filtered.length?'disabled':''}>Next</button></div>`:''}`;
    }
    target.onclick=e=>{
        const button=e.target.closest('button');
        if(!button)return;
        const {step,email,op}=button.dataset;
        if(step){offset+=Number(step);renderRows()}
        else if(email && op)change(root,email,op);
    };
    search.oninput=()=>{offset=0;renderRows()};
    renderRows();
};
})();

