(() => {
  'use strict';

  async function download(name, password) {
    const response = await fetch('index.php?api=backups.download', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.Panel.boot.csrf},
      body: JSON.stringify({name, password})
    });
    if (!response.ok || !response.headers.get('Content-Type')?.startsWith('application/zip')) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error || 'Download failed. Refresh and try again.');
    }
    const link = document.createElement('a');
    link.download = name;
    link.href = URL.createObjectURL(await response.blob());
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  }

  window.renderBackups = async function renderBackups(root) {
    const {api, escape: esc, icon, bytes, modal, toast, onError, fmt, $} = window.Panel;
    const host = document.createElement('div');
    host.className = 'ccbk';
    root.replaceChildren(host);
    const date = timestamp => fmt(timestamp, {
      day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false
    });
    let state = await api('backups.list');
    let busy = false;

    function draw() {
      const {items, schedule, available, manualLimit, dailyLimit, worker, windows} = state;
      const manual = items.filter(item => item.mode === 'manual').length;
      const size = items.reduce((total, item) => total + item.size, 0);
      const recent = schedule.checked && Date.now() / 1000 - schedule.checked < 1800;
      const description = !schedule.enabled ? 'Off' : recent ? 'Worker active' : 'Waiting for worker';
      const entries = items.map((item, i) => `
        <li class="bk-row">
          <span class="bk-file">${icon('file-archive', 19)}</span>
          <div class="bk-name">
            <strong>${esc(date(item.created))}</strong>
            <span title="${esc(item.name)}">${esc(item.name)}</span>
          </div>
          <span class="bk-tag ${item.mode}">${item.mode === 'manual' ? 'Manual' : 'Daily'}</span>
          <span class="bk-size">${esc(bytes(item.size))}</span>
          <div class="bk-actions">
            <button class="btn" type="button" data-download="${i}" title="Download" aria-label="Download ${esc(item.name)}">${icon('download', 16)}<span>Download</span></button>
            <button class="btn" type="button" data-delete="${i}" title="Delete" aria-label="Delete ${esc(item.name)}">${icon('trash-2', 16)}</button>
          </div>
        </li>`).join('');
      host.innerHTML = `
        <section class="bk-card">
          <div class="bk-heading">
            <div class="bk-title">
              <span class="bk-symbol">${icon('hard-drive-download', 22)}</span>
              <div><h2>Local backups</h2><p>${items.length} saved · ${esc(bytes(size))} used · ${manual} of ${manualLimit} manual slots</p></div>
            </div>
            <button type="button" class="btn primary" data-run ${!available || manual >= manualLimit ? 'disabled' : ''}>${icon('plus', 16)} Create backup</button>
          </div>
          ${!available ? '<p class="bk-warning" role="alert">Enable PHP ZipArchive to create backups.</p>' : ''}
          ${manual >= manualLimit ? '<p class="bk-warning">Download and remove an old manual backup to free a slot.</p>' : ''}
          ${entries ? `<ul class="bk-items">${entries}</ul>` : `
            <div class="bk-empty">
              ${icon('archive', 31)}<strong>No backups yet</strong>
              <p>Create a ZIP with your panel settings, SQLite databases and private workspace files.</p>
            </div>`}
          <div class="bk-foot">
            <p>${icon('lock-keyhole', 15)} Archive contents include account credentials and two-factor secrets. Store downloads securely.</p>
            <details>
              <summary>What is included?</summary>
              <p>The ZIP includes the panel database, hosting SQLite databases and regular files in File Manager. It excludes Trash, login sessions, deployed server files and external services. Links stop the backup.</p>
              <p>Limit per backup is 96 MiB of input, ${state.maxEntries.toLocaleString()} items and 64 hosting databases. Archives are unencrypted. Keep a protected copy off the host.</p>
            </details>
          </div>
        </section>
        <section class="bk-card bk-schedule">
          <div class="bk-heading">
            <div class="bk-title">
              <span class="bk-symbol">${icon('clock', 21)}</span>
              <div><h2>Daily schedule</h2><p>Keep the latest ${dailyLimit} daily backups.</p></div>
            </div>
            <span class="bk-tag ${schedule.enabled && recent ? 'daily' : ''}">${description}</span>
          </div>
          <form class="bk-form">
            <label class="bk-enable"><input type="checkbox" name="enabled" ${schedule.enabled ? 'checked' : ''}> Enable daily backups</label>
            <label class="bk-time">Start at or after <input class="input" type="time" name="time" required value="${esc(schedule.time)}"> <span>${esc(schedule.timezone)}</span></label>
            <button class="btn" type="submit">Save schedule</button>
          </form>
          <div class="bk-foot">
            <p>${schedule.checked ? `Last worker check on ${esc(date(schedule.checked))}` : 'No worker check recorded. Configure the scheduler on your host to run daily backups.'}</p>
            <details ${schedule.enabled && !recent ? 'open' : ''}>
              <summary>${windows ? 'Windows Task Scheduler setup' : 'Cron setup'}</summary>
              <p>Run the worker every 15 minutes under the panel account with the same CCP_DATA path. It creates one daily ZIP after the selected time. Saving this form does not install a scheduled task.</p>
              <code>${windows ? `php.exe &quot;${esc(worker)}&quot; --due` : `*/15 * * * * /usr/bin/php &quot;${esc(worker)}&quot; --due`}</code>
            </details>
          </div>
        </section>`;
    }

    async function update(action, payload, message, button) {
      if (busy) return;
      busy = button.disabled = true;
      const label = button.innerHTML;
      button.textContent = action === 'backups.run' ? 'Creating backup…' : 'Saving…';
      try {
        state = await api(action, payload);
        draw();
        toast(message);
      } catch (error) {
        onError(error);
      } finally {
        busy = button.disabled = false;
        button.innerHTML = label;
      }
    }

    function requestPassword(item, remove) {
      const title = remove ? 'Delete backup' : 'Download backup';
      const dialog = modal(title, `<form class="stack">
        <p class="quiet">${remove ? 'This permanently removes the selected ZIP from the host.' : 'This unencrypted ZIP may contain two-factor secrets. Store it securely.'}</p>
        <strong class="bk-archive-name">${esc(item.name)}</strong>
        <label>Administrator password<input class="input" required name="password" type="password" autocomplete="current-password"></label>
        <div class="inline-error" role="alert" hidden></div>
        <div class="form-actions">
          <button class="btn" type="button">Cancel</button>
          <button class="btn ${remove ? 'bk-remove' : 'primary'}" type="submit">${title}</button>
        </div>
      </form>`);
      $('form button[type=button]', dialog).onclick = () => dialog.close();
      $('form', dialog).onsubmit = async event => {
        event.preventDefault();
        if (busy) return;
        const form = event.target;
        const password = form.elements.password.value;
        const button = $('button[type=submit]', form);
        const warning = $('.inline-error', form);
        form.elements.password.value = '';
        warning.hidden = busy = button.disabled = true;
        button.textContent = remove ? 'Deleting…' : 'Preparing…';
        try {
          if (remove) {
            state = await api('backups.delete', {name: item.name, password});
            draw();
            toast('Backup deleted');
          } else {
            await download(item.name, password);
          }
          dialog.close();
        } catch (error) {
          warning.textContent = error.message;
          warning.hidden = false;
          form.elements.password.focus();
        } finally {
          busy = button.disabled = false;
          button.textContent = title;
        }
      };
    }

    host.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button || busy) return;
      if (button.hasAttribute('data-run')) update('backups.run', {}, 'Backup created', button);
      if (button.hasAttribute('data-download')) requestPassword(state.items[button.dataset.download], false);
      if (button.hasAttribute('data-delete')) requestPassword(state.items[button.dataset.delete], true);
    });
    host.addEventListener('submit', event => {
      event.preventDefault();
      const fields = event.target.elements;
      update('backups.schedule', {enabled: fields.enabled.checked, time: fields.time.value},
        'Backup schedule saved', $('button[type=submit]', event.target));
    });
    draw();
  };
})();
