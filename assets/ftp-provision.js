(() => {
'use strict';
const {api, icon, escape: esc, modal, toast, $, confirm} = window.Panel;
const actions = {create:'Provision', reset:'Reset password', suspend:'Suspend', resume:'Resume'};

window.renderFTP = async root => {
    let state, query = '', busy = false;
    root.classList.add('ftps');
    function controls(item) {
        if (!state.ready) return '<span class="quiet">Connect the service</span>';
        const button = op => `<button class="btn ${op==='create'?'primary':''}" data-ftps="${op}" data-name="${esc(item.name)}">${actions[op]}</button>`;
        if (item.enabled === true) return (item.eligible ? button('reset') : '') + button('suspend');
        if (!item.current) return '<a class="btn" href="#ftp">Check inventory</a>';
        if (!item.eligible) return '<span class="quiet">Login exceeds 127 characters</span>';
        return button(item.enabled === false ? 'resume' : 'create');
    }
    function drawAccounts() {
        const rows = state.accounts.filter(item => item.name.includes(query.toLowerCase().trim()));
        const contents = $('.ftps-list', root);
        if (!rows.length) {
            contents.innerHTML = query
                ? '<div class="ftps-empty">No matching login.</div>'
                : `<div class="ftps-empty stack"><span class="pict">${icon('folder-sync',22)}</span><h3>No FTP accounts yet</h3>
                    <p class="quiet">Add a website and an FTP account to the directory, then provision its login here.</p>
                    <a class="btn primary" href="#ftp">${icon('plus',16)}Add FTP account</a></div>`;
            return;
        }
        contents.innerHTML = `<table class="sheet"><thead><tr><th>Login</th><th>Server access</th><th>Actions</th></tr></thead>
        <tbody>${rows.map(item => {
            const label = !state.ready ? 'Unknown' : item.enabled === true ? 'Enabled' : item.enabled === false ? 'Suspended' : 'Unprovisioned';
            return `<tr><td><strong>${esc(item.name)}</strong>${!item.current ? '<small>Inventory entry or website inactive</small>':''}</td>
            <td><span class="tag ${item.enabled === true?'green':''}">${label}</span></td>
            <td><div class="row">${controls(item)}</div></td></tr>`;
        }).join('')}</tbody></table>`;
    }
    async function load() {
        state = await api('ftp.list');
        if (!root.isConnected) return;
        const enabled = state.accounts.filter(item => item.enabled === true).length;
        const warning = state.accounts.filter(item => !item.current && item.enabled === true).length;
        root.innerHTML = `<div class="stack">
            <section class="surface pad stack">
                <div class="block-top"><div class="row"><span class="pict">${icon('shield-check',23)}</span>
                    <div><h2>Pure-FTPd</h2><p class="quiet">Explicit TLS for sign-in and file transfers</p></div></div>
                    <span class="tag ${state.ready?'green':''}">${state.ready?'Service active':'Setup required'}</span></div>
                <div class="ftps-info">
                    <div><small>Control port</small><b>2121 / TCP</b></div>
                    <div><small>Passive ports</small><b>42000–42049</b></div>
                    <div><small>Home directory</small><b>Private per login</b></div>
                    <div><small>Enabled logins</small><b>${state.ready?enabled:'Unknown'}</b></div>
                </div>
                ${state.ready ? '' : `<p class="quiet">${esc(state.message)}</p>`}
                ${warning ? `<div role="alert" class="inline-error">${warning} enabled login(s) have an inactive inventory entry or website. Suspend access here if required.</div>` : ''}
                <details ${state.ready?'':'open'}><summary>${state.ready?'Connection details':'Set up on Ubuntu'}</summary>
                    ${!state.ready ? `<ol class="quiet">
                    <li>Install the managed Ubuntu agent and Pure-FTPd with PureDB and TLS.</li>
                    <li>Follow <b>FTP.md</b> to configure the dedicated account, private folders and certificate.</li>
                    <li>Start <b>cloud-core-ftps.service</b> and refresh this page.</li></ol>` : ''}
                    <p class="quiet">Use the server hostname on the certificate, the full login including @domain and “Require explicit FTP over TLS” in your client. Each login sees its own folder under <code>/srv/cloud-core-ftps</code>. Website files stay separate.</p>
                </details>
            </section>
            <section class="surface">
                <div class="row sheet-tools"><h2>Virtual accounts</h2><div class="row">
                    <input type="search" class="input" value="${esc(query)}" placeholder="Search logins" aria-label="Search logins">
                    <a class="btn" href="#ftp">${icon('folder-sync',16)}FTP inventory</a>
                    <button class="btn" data-ftps="refresh" aria-label="Refresh FTPS accounts">${icon('refresh-cw',16)}</button>
                </div></div>
                <div class="ftps-list sheet-wrap"></div>
            </section>
            <p class="quiet">Archiving an entry keeps its server access unchanged. Suspend it here to block new sessions. Back up FTPS data separately.</p>
        </div>`;
        $('input[type=search]',root).oninput = event => { query = event.target.value; drawAccounts(); };
        drawAccounts();
    }

    async function change(op, name, password) {
        await api('ftp.' + op, {name, password, confirmed:true});
        toast({create:'FTPS login provisioned', reset:'FTPS password changed', suspend:'New sign-ins blocked', resume:'FTPS login restored'}[op]);
        try { await load(); }
        catch (err) { toast('Change saved. Refresh to check the latest status.','error'); }
    }

    function passwordForm(op, name) {
        const box = modal(actions[op] + ' · FTPS', `<form class="stack ftps-form">
            <strong>${esc(name)}</strong><p class="quiet">${op === 'create'
                ? 'This creates an enabled login with a new private folder on the server.'
                : 'This immediately changes the password for new sessions. Existing connections remain open.'}</p>
            <label>New password<input type="password" minlength="12" maxlength="72" class="input" name="password" autocomplete="new-password" required>
            <small>Use 12–72 printable ASCII characters without spaces.</small></label>
            <label>Confirm password<input class="input" type="password" name="repeat" autocomplete="new-password" required></label>
            <div class="inline-error" role="alert" hidden></div>
            <div class="form-actions"><button class="btn" type="button">Cancel</button><button type="submit" class="btn primary">${actions[op]}</button></div></form>`);
        const form = $('form',box), error = $('.inline-error',form), button = $('button[type=submit]',form);
        $('button[type=button]',form).onclick = () => box.close();
        form.onsubmit = async event => {
            event.preventDefault();
            if (busy) return;
            busy = true;
            button.disabled = true;
            error.hidden = true;
            try {
                if (form.elements.password.value !== form.elements.repeat.value) throw Error('The passwords do not match.');
                await change(op, name, form.elements.password.value);
                form.reset();
                box.close();
            } catch (err) {
                error.textContent = err.message;
                error.hidden = false;
                if (!box.open) toast(err.message,'error');
            } finally { busy = false; button.disabled = false; }
        };
    }

    root.onclick = async event => {
        const button = event.target.closest('button[data-ftps]');
        if (busy || !button) return;
        const {ftps:op, name} = button.dataset;
        if (op === 'create' || op === 'reset') return passwordForm(op,name);
        busy = true;
        button.disabled = true;
        try {
            if (op === 'refresh') return await load();
            const info = op === 'suspend' ? 'New sign-ins will be blocked. Current sessions and files will remain in place.'
                : 'This restores access to the private folder using the existing password.';
            if (await confirm(actions[op] + ' ' + name + '?', info)) await change(op,name);
        } catch (err) { toast(err.message,'error'); }
        finally { busy = false; button.disabled = false; }
    };
    await load();
};
})();
