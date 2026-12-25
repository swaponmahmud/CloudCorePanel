(() => {
  'use strict';
  const formatSize = bytes => {
    const n = Math.min(3, Math.floor(Math.log(Math.max(1, bytes)) / Math.log(1024)));
    return Number((bytes / 1024 ** n).toFixed(n === 0 ? 0 : 1)) + ' ' + ['B', 'KB', 'MB', 'GB'][n];
  };
  const dateTime = new Intl.DateTimeFormat('en-GB', {
    year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'
  });
  const fileIcon = entry => {
    if (entry.folder) return 'folder';
    if (/\.(php|js|mjs|ts|html?|css|py|sh|sql|json|xml|yml|yaml|jsx|rb|go)$/i.test(entry.name)) return 'file-code';
    return /\.(txt|md|log|conf|ini|csv)$/i.test(entry.name) ? 'file-text' : 'file';
  };

  window.renderFiles = async function renderFiles(root, startPath = '') {
    const {api, toast, escape: esc, icon, prompt, confirm} = window.Panel;
    const host = document.createElement('section');
    host.className = 'ccfm';
    root.replaceChildren(host);
    const linkPath = new URLSearchParams(location.hash.split('?')[1] || '').get('path');
    let path = startPath || linkPath || '';
    let trashed = false, busy = false, entries = [], limits = {}, skipped = 0;
    const $ = selector => host.querySelector(selector);
    const btn = (action, label, glyph, style = '') =>
      `<button type="button" data-fm="${action}" class="cf-btn ${style}" title="${label}" aria-label="${label}">${icon(glyph, 16)}<span>${label}</span></button>`;
    const round = (action, label, glyph, style = '') => btn(action, label, glyph, 'cf-round ' + style);
    const fail = e => toast(e.message || 'The file operation could not be completed.', 'error');
    host.innerHTML = `
      <div class="cf-head">
        <div class="cf-heading"><div class="cf-symbol">${icon('folder-open', 22)}</div>
          <div><h2>Private workspace</h2><span class="cf-info">Reading folders…</span></div>
        </div>
        <div class="cf-tools">
          ${btn('folder', 'New folder', 'folder-plus')}
          ${btn('file', 'New file', 'file-plus')}
          ${btn('upload', 'Upload', 'upload', 'cf-primary')}
          <input class="cf-input" type="file" multiple hidden>
        </div>
      </div>
      <div class="cf-bar">
        <nav aria-label="Folder path" class="cf-path"></nav>
        <div class="cf-tools">
          <label class="cf-search">${icon('search', 16)}<input type="search" placeholder="Find in folder" aria-label="Find in folder"></label>
          <select class="cf-sort" aria-label="Sort files">
            <option value="name">Name A–Z</option><option value="mtime">Newest first</option><option value="size">Largest first</option>
          </select>
          ${round('refresh', 'Refresh', 'refresh-cw')}
          ${btn('trash-view', 'Trash', 'trash-2')}
        </div>
      </div>
      <div class="cf-list"></div>
      <div class="cf-foot" role="status"></div>
      <div class="cf-drag" hidden>${icon('upload', 26)} Drop files to upload</div>
    `;

    const find = $('.cf-search input');
    const sort = $('.cf-sort');
    const picker = $('.cf-input');
    const breadcrumb = () => {
      const parts = path ? path.split('/') : [];
      const trail = trashed ? ['Trash'] : parts;
      $('.cf-path').innerHTML = `<button type="button" data-fm="home">${icon('folder', 16)} Files</button>`
        + trail.map((name, i) => `${icon('chevron-right', 14)}<button type="button" data-fm="crumb" data-level="${i + 1}" ${i === trail.length - 1 ? 'aria-current="page" disabled' : ''}>${esc(name)}</button>`).join('');
      $('.cf-path').scrollLeft = $('.cf-path').scrollWidth;
    };

    function draw() {
      const key = sort.value;
      const term = find.value.trim().toLowerCase();
      const sorted = entries.map((entry, i) => ({...entry, i}))
        .filter(entry => (trashed ? entry.path : entry.name).toLowerCase().includes(term))
        .sort((a, b) => Number(b.folder) - Number(a.folder)
          || (key !== 'name' ? b[key] - a[key] : 0)
          || a.name.localeCompare(b.name, undefined, {numeric: true, sensitivity: 'base'}));
      const total = entries.reduce((sum, entry) => sum + (entry.folder ? 0 : entry.size), 0);
      $('.cf-info').textContent = (term ? sorted.length + ' of ' : '') + entries.length
        + (entries.length === 1 ? ' item' : ' items') + ' · ' + formatSize(total)
        + (trashed ? ' in deleted files' : ' in this folder’s files');
      $('.cf-foot').textContent = skipped ? 'Skipped ' + skipped + ' inaccessible or unsupported items.'
        : trashed ? 'Restore parent folders first. Items in Trash still use disk space.'
        : `Private files are kept outside the web root. Upload up to ${formatSize(limits.uploadLimit)} per file · Editor ${formatSize(limits.editLimit)} · Download ${formatSize(limits.downloadLimit)}`;
      if (!sorted.length) {
        $('.cf-list').innerHTML = `<div class="cf-empty">
          <div class="cf-symbol">${icon(term ? 'search' : trashed ? 'trash-2' : 'folder-open', 28)}</div>
          <strong>${term ? 'No matching items' : trashed ? 'Trash is empty' : 'This folder is empty'}</strong>
          <span>${term ? 'Try a different file name.' : trashed ? 'Deleted files and folders will appear here.' : 'Drop files here or create a new folder.'}</span>
          ${term ? btn('clear', 'Clear search', 'x') : trashed ? btn('home', 'Back to files', 'folder') : ''}
        </div>`;
        return;
      }
      $('.cf-list').innerHTML = `<table>
        <thead><tr><th>Name</th><th>Size</th><th>${trashed ? 'Deleted' : 'Modified'}</th><th>Actions</th></tr></thead>
        <tbody>${sorted.map(entry => {
          const size = entry.folder ? '—' : formatSize(entry.size);
          const date = dateTime.format(new Date(entry.mtime * 1000));
          const label = esc(entry.name);
          const glyph = `<span class="cf-type ${entry.folder ? 'cf-dir' : ''}">${icon(fileIcon(entry), 18)}</span>`;
          const name = trashed
            ? `<div class="cf-name">${glyph}<span>${label}<small>${esc(entry.path)}</small></span></div>`
            : `<button type="button" data-fm="open" class="cf-name" title="${label}">${glyph}<span>${label}<small class="cf-mobile">${entry.folder ? 'Folder' : size} · ${date}</small></span></button>`;
          const actions = trashed ? btn('restore', 'Restore', 'undo-2')
            : (entry.folder ? '' : round('download', 'Download', 'download'))
              + round('rename', 'Rename', 'pencil') + round('delete', 'Move to Trash', 'trash-2', 'cf-danger');
          return `<tr data-index="${entry.i}"><td>${name}</td><td>${size}</td><td>${date}</td><td><div class="cf-tools">${actions}</div></td></tr>`;
        }).join('')}</tbody>
      </table>`;
    }

    async function load(reset = false) {
      if (reset) find.value = '';
      breadcrumb();
      $('.cf-head .cf-tools').hidden = trashed;
      $('[data-fm="trash-view"]').classList.toggle('cf-active', trashed);
      $('[data-fm="trash-view"]').setAttribute('aria-pressed', String(trashed));
      find.placeholder = trashed ? 'Find in Trash' : 'Find in folder';
      try {
        const data = await api(trashed ? 'files.trashed' : 'files.list', {path});
        if (!trashed) limits = data;
        entries = data.items;
        skipped = data.skipped;
        find.disabled = sort.disabled = false;
        draw();
      } catch (e) {
        entries = [];
        find.disabled = sort.disabled = true;
        $('.cf-info').textContent = 'Folder unavailable';
        $('.cf-list').innerHTML = `<div class="cf-empty"><strong>${esc(e.message)}</strong>${btn('home', 'Back to files', 'folder')}</div>`;
        $('.cf-foot').textContent = '';
      }
    }

    async function locked(fn) {
      if (busy) return;
      busy = true;
      host.setAttribute('aria-busy', 'true');
      try { await fn(); } catch (e) { fail(e); }
      finally { busy = false; host.removeAttribute('aria-busy'); }
    }

    async function upload(list) {
      if (trashed || list.length === 0) return;
      let ok = 0;
      let error = '';
      for (const file of list) {
        if (!host.isConnected) return;
        $('.cf-info').textContent = 'Uploading ' + file.name + '…';
        try {
          if (file.size > limits.uploadLimit) throw new Error('Upload limit is ' + formatSize(limits.uploadLimit) + ' per file.');
          const form = new FormData();
          form.append('file', file);
          form.append('path', path);
          await api('files.upload', form);
          ok++;
        } catch (e) {
          if (!error) error = file.name + ' · ' + e.message;
        }
      }
      await load();
      if (error) toast(`${ok} of ${list.length} uploaded. ${error}`, 'error');
      else toast(ok === 1 ? 'File uploaded' : ok + ' files uploaded', 'success');
    }

    async function download(entry) {
      if (entry.size > limits.downloadLimit) throw new Error('Download limit is ' + formatSize(limits.downloadLimit) + ' per file.');
      const result = await api('files.download', {path: entry.path});
      const data = atob(result.base64);
      const bytes = new Uint8Array(data.length);
      for (let i = 0; i < data.length; i++) bytes[i] = data.charCodeAt(i);
      const anchor = document.createElement('a');
      anchor.href = URL.createObjectURL(new Blob([bytes], {type: 'application/octet-stream'}));
      anchor.download = result.name;
      host.append(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(anchor.href), 30000);
    }

    async function edit(entry) {
      if (entry.size > limits.editLimit) throw new Error('Editor limit is ' + formatSize(limits.editLimit) + '. Use Download to open this file.');
      const data = await api('files.read', {path: entry.path});
      if (!host.isConnected) return;
      const dialog = document.createElement('dialog');
      dialog.className = 'cf-editor';
      dialog.setAttribute('aria-label', 'Text editor');
      dialog.innerHTML = `
        <div class="cf-head"><div class="cf-heading">${icon('file-code', 20)}<strong>${esc(entry.path)}</strong></div>
          ${round('close', 'Close editor', 'x')}
        </div>
        <textarea aria-label="File contents" spellcheck="false" autocomplete="off" wrap="off" autocapitalize="off"></textarea>
        <div class="cf-editbar">
          <span class="cf-state"></span>
          <div class="cf-tools">${btn('close', 'Close', 'x')}${btn('save', 'Save', 'save', 'cf-primary')}</div>
        </div>`;
      host.append(dialog);
      const area = dialog.querySelector('textarea');
      area.value = data.content;
      const save = dialog.querySelector('[data-fm="save"]');
      const state = dialog.querySelector('.cf-state');
      const crlf = data.content.includes('\r\n') && !/(^|[^\r])\n/.test(data.content);
      let original = area.value;
      let saving = false;
      const update = () => {
        save.disabled = saving || area.value === original;
        const line = area.value.slice(0, area.selectionStart).split('\n').length;
        state.textContent = `Line ${line} · UTF-8 · ${saving ? 'Saving…' : area.value === original ? 'Saved' : 'Unsaved changes'}`;
        state.classList.remove('cf-problem');
      };
      async function commit() {
        if (saving || original === area.value) return;
        saving = area.readOnly = true;
        update();
        try {
          const content = crlf ? area.value.replace(/\n/g, '\r\n') : area.value;
          const result = await api('files.save', {path: entry.path, content, version: data.version});
          data.version = result.version;
          original = area.value;
          saving = area.readOnly = false;
          update();
          await load();
        } catch (e) {
          saving = area.readOnly = false;
          update();
          state.classList.add('cf-problem');
          state.textContent = e.message;
        }
      }
      async function close() {
        if (saving) return;
        if (original !== area.value && !await confirm('Discard changes?', 'Unsaved edits to ' + entry.name + ' will be lost.')) return;
        dialog.close();
        dialog.remove();
      }
      dialog.addEventListener('cancel', e => { e.preventDefault(); close(); });
      dialog.addEventListener('click', e => {
        e.stopPropagation();
        const op = e.target.closest('button')?.dataset.fm;
        if (op === 'close') close();
        if (op === 'save') commit();
      });
      dialog.addEventListener('keydown', e => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
          e.preventDefault();
          commit();
        }
      });
      for (const event of ['input', 'click', 'keyup']) area.addEventListener(event, update);
      update();
      dialog.showModal();
      area.focus();
      area.setSelectionRange(0, 0);
    }

    async function handle(action, button) {
      const row = button.closest('[data-index]');
      const entry = row ? entries[Number(row.dataset.index)] : null;
      switch (action) {
        case 'clear': find.value = ''; draw(); find.focus(); return;
        case 'home': trashed = false; path = ''; return load(true);
        case 'crumb': path = path.split('/').slice(0, Number(button.dataset.level)).join('/'); return load(true);
        case 'trash-view': trashed = !trashed; return load(true);
        case 'refresh': return load();
        case 'upload': picker.click(); return;
        case 'open':
          if (!entry.folder) return edit(entry);
          path = entry.path;
          return load(true);
        case 'download': return download(entry);
        case 'file':
        case 'folder': {
          const name = await prompt('New ' + action, action === 'folder' ? 'Folder name' : 'File name', '');
          if (!name) return;
          const result = await api('files.create', {path, name, kind: action});
          await load(true);
          const created = entries.find(item => item.path === result.path);
          if (action === 'file' && created) await edit(created);
          else toast('Folder created', 'success');
          return;
        }
        case 'rename': {
          const name = await prompt('Rename item', 'New name', entry.name);
          if (!name || name === entry.name) return;
          await api('files.rename', {path: entry.path, name});
          toast('Item renamed', 'success');
          return load(true);
        }
        case 'delete':
          if (!await confirm('Move to Trash?', 'You can restore ' + entry.name + (entry.folder ? ' and its contents' : '') + ' from Trash.')) return;
          await api('files.trash', {path: entry.path});
          toast('Moved to Trash', 'success');
          return load();
        case 'restore':
          await api('files.restore', {id: entry.id});
          toast('Restored to ' + entry.path, 'success');
          return load();
      }
    }
    host.addEventListener('click', e => {
      const button = e.target.closest('button[data-fm]');
      if (button) locked(() => handle(button.dataset.fm, button));
    });
    find.addEventListener('input', draw);
    sort.addEventListener('change', draw);
    picker.addEventListener('change', () => {
      const files = Array.from(picker.files);
      picker.value = '';
      locked(() => upload(files));
    });
    const drag = $('.cf-drag');
    host.addEventListener('dragover', e => {
      if (!e.dataTransfer.types.includes('Files')) return;
      e.preventDefault();
      if (!busy && !trashed && !$('.cf-editor')) drag.hidden = false;
    });
    host.addEventListener('dragleave', e => {
      if (!host.contains(e.relatedTarget)) drag.hidden = true;
    });
    host.addEventListener('drop', e => {
      e.preventDefault();
      drag.hidden = true;
      if (!$('.cf-editor')) locked(() => upload(Array.from(e.dataTransfer.files)));
    });
    await locked(() => load());
  };
})();
