/* Dashboard: live stats, upload pipeline, cluster tiles. */
(function () {
  'use strict';

  const api = window.CloudStore;
  const { request, toast, bytes, el, relativeTime } = api;

  const state = { file: null };

  /* --- rendering ---------------------------------------------------------- */

  function renderStats(data) {
    const summary = data.summary || {};
    const cluster = data.cluster || {};

    setText('stat-documents', summary.total_documents != null ? summary.total_documents : '0');
    setText('stat-today', (summary.uploaded_today || 0) + '');
    setText('stat-storage', summary.total_display || bytes(summary.total_bytes));
    setText('stat-bucket', summary.bucket || '—');
    setText('stat-nodes', cluster.total_members != null ? cluster.total_members : '—');
    setText('stat-alive', (cluster.alive_members || 0) + ' of ' + (cluster.total_members || 0) + ' nodes');
    setText('stat-leader', cluster.leader_id ? 'Node ' + cluster.leader_id : 'Electing');
    setText('stat-leader-prio', cluster.leader_priority == null ? '—' : 'P' + cluster.leader_priority);
    setText('stat-term', cluster.term == null ? '—' : String(cluster.term));

    renderRecent(data.activity || []);
    renderCategories(summary.categories || {}, summary.total_documents || 0);
    renderStorage(data.storage_status || {});
    renderCluster(cluster, data);
  }

  function renderRecent(items) {
    const body = document.getElementById('recent-body');
    if (!body) return;
    body.innerHTML = '';
    if (!items.length) {
      const row = el('tr');
      const cell = el('td');
      cell.colSpan = 5;
      cell.appendChild(el('p', 'tiny muted', 'No documents yet — upload the first one above.'));
      cell.style.padding = '18px 16px';
      row.appendChild(cell);
      body.appendChild(row);
      return;
    }
    items.forEach(function (item) {
      const row = el('tr');
      const fileCell = el('td');
      const wrap = el('div', 'cell-file');
      wrap.appendChild(badge(item.filename));
      const text = el('div', 'cell-file__text');
      const link = el('a', 'cell-file__name', item.name || item.filename);
      link.href = '/documents/' + encodeURIComponent(item.id);
      text.appendChild(link);
      text.appendChild(el('span', 'cell-file__sub', item.id));
      wrap.appendChild(text);
      fileCell.appendChild(wrap);
      row.appendChild(fileCell);

      const catCell = el('td');
      catCell.appendChild(el('span', 'tag', item.category || 'Other'));
      row.appendChild(catCell);

      row.appendChild(el('td', 'num nowrap', item.size_display || bytes(item.size_bytes)));
      row.appendChild(el('td', 'nowrap muted', relativeTime(item.uploaded_at)));

      const nodeCell = el('td', 'nowrap');
      nodeCell.appendChild(el('span', 'tag tag--mono', 'N' + (item.uploaded_by_node || '?')));
      row.appendChild(nodeCell);
      body.appendChild(row);
    });
  }

  function renderCategories(categories, total) {
    const host = document.getElementById('category-bars');
    if (!host) return;
    host.innerHTML = '';
    const entries = Object.keys(categories);
    if (!entries.length || !total) {
      host.appendChild(el('p', 'tiny muted', 'No categories yet.'));
      return;
    }
    const max = Math.max.apply(null, entries.map(function (key) { return categories[key]; }).concat([1]));
    entries.forEach(function (name) {
      const row = el('div', 'bar-row');
      row.appendChild(el('span', 'bar-row__label', name));
      const track = el('div', 'bar-row__track');
      const fill = el('div', 'bar-row__fill');
      fill.style.width = Math.round((categories[name] / max) * 100) + '%';
      track.appendChild(fill);
      row.appendChild(track);
      row.appendChild(el('span', 'bar-row__value', String(categories[name])));
      host.appendChild(row);
    });
  }

  function renderStorage(storage) {
    const pill = document.getElementById('storage-pill');
    if (pill) {
      const ok = !!storage.connected;
      pill.innerHTML = '';
      const span = el('span', 'status-pill' + (ok ? '' : ' status-pill--bad'));
      span.appendChild(el('span', 'status-pill__dot'));
      span.appendChild(document.createTextNode(ok ? 'Connected' : 'Unavailable'));
      pill.appendChild(span);
    }
    setText('storage-bucket', storage.bucket || '—');
    setText('storage-backend', (storage.backend || '—').toUpperCase() + (storage.backend === 'local' ? ' (dev mirror)' : ''));
    setText('storage-credentials', storage.credential_source || '—');
  }

  function renderCluster(cluster, data) {
    const map = document.getElementById('cluster-map');
    if (map) {
      map.innerHTML = '';
      const members = (cluster.members || []).slice().sort(function (a, b) {
        return Number(a.node_id || 0) - Number(b.node_id || 0);
      });
      members.forEach(function (member, index) {
        if (index > 0) map.appendChild(el('span', 'cluster-link'));
        const tile = el('div', 'node-tile');
        const isLeader = String(cluster.leader_id) === String(member.node_id);
        if (isLeader) tile.classList.add('is-leader');
        if (!member.alive) tile.classList.add('is-down');

        const head = el('div', 'node-tile__head');
        head.appendChild(el('span', 'node-tile__name', 'Node ' + (member.node_id || '?') + (member.local ? ' · you' : '')));
        head.appendChild(el('span', 'node-tile__prio', 'P' + (member.priority == null ? '—' : member.priority)));
        tile.appendChild(head);

        const role = el('div', 'node-tile__role ' + (!member.alive ? 'node-tile__role--down' : isLeader ? 'node-tile__role--leader' : 'node-tile__role--follower'));
        role.textContent = !member.alive ? '● unreachable' : isLeader ? '★ coordinator' : '○ follower';
        tile.appendChild(role);
        tile.appendChild(el('div', 'node-tile__meta', member.local ? 'this container' : (member.url || '').replace(/^https?:\/\//, '')));
        map.appendChild(tile);
      });
    }

    // Single-node mode is not a failure: it is a deployment with one container.
    // Say so explicitly instead of inventing a second member tile with fake data.
    const hint = document.getElementById('single-node-hint');
    if (hint) {
      hint.hidden = !cluster.single_node;
      if (cluster.single_node) {
        hint.textContent =
          'Only one container is configured here. Run docker compose up -d to add ' +
          'node 2 (priority 20) and enable a real election.';
      }
    }

    setText('cluster-state', titleCase(cluster.election_state || 'stable'));
    setText('cluster-term', cluster.term == null ? '—' : String(cluster.term));
    setText('cluster-changed', cluster.leader_changed_ago_seconds != null ? api.clock(cluster.leader_changed_ago_seconds) + ' ago' : '—');

    if (cluster.split_brain_note) {
      const note = document.getElementById('split-brain-note');
      if (note) note.hidden = false;
      setText('split-brain-text', cluster.split_brain_note);
    }

    const status = !data.storage_status || data.storage_status.connected === false
      ? 'degraded'
      : (cluster.election_state === 'stable' ? 'healthy' : 'electing');
    api.setChip(status);
  }

  function badge(filename) {
    const ext = String(filename || '').split('.').pop().toLowerCase();
    const tones = {
      pdf: 'rose', doc: 'blue', docx: 'blue', rtf: 'blue',
      xls: 'green', xlsx: 'green', csv: 'green',
      ppt: 'amber', pptx: 'amber',
      png: 'violet', jpg: 'violet', jpeg: 'violet', webp: 'violet', gif: 'violet', svg: 'violet',
      zip: 'slate', tar: 'slate', gz: 'slate',
    };
    const node = el('span', 'file-badge file-badge--' + (tones[ext] || 'cyan'), (ext || 'file').toUpperCase().slice(0, 4));
    return node;
  }

  function setText(id, text) {
    const node = document.getElementById(id);
    if (node) node.textContent = text;
  }

  function titleCase(text) {
    return String(text || '').replace(/^./, function (char) { return char.toUpperCase(); });
  }

  /* --- data --------------------------------------------------------------- */

  async function load() {
    try {
      const data = await request('/api/stats');
      renderStats(data);
    } catch (err) {
      toast('error', 'Could not load statistics', err.message);
      api.setChip('degraded');
    }
  }

  /* --- upload ------------------------------------------------------------- */

  function setFile(file) {
    state.file = file;
    const box = document.getElementById('selected-file');
    const submit = document.getElementById('upload-submit');
    if (!file) {
      box.classList.remove('is-visible');
      submit.disabled = true;
      return;
    }
    const ext = file.name.split('.').pop().toLowerCase();
    document.getElementById('selected-badge').textContent = ext.toUpperCase().slice(0, 4);
    document.getElementById('selected-name').textContent = file.name;
    document.getElementById('selected-size').textContent = bytes(file.size);
    box.classList.add('is-visible');
    submit.disabled = false;
  }

  function bindUpload() {
    const input = document.getElementById('file-input');
    const zone = document.getElementById('dropzone');
    const form = document.getElementById('upload-form');
    const browse = document.getElementById('browse-btn');
    const clear = document.getElementById('clear-file');

    browse.addEventListener('click', function () { input.click(); });
    zone.addEventListener('click', function (event) {
      if (event.target.closest('button') || event.target.closest('input')) return;
      input.click();
    });
    input.addEventListener('change', function () { setFile(input.files[0] || null); });
    clear.addEventListener('click', function () {
      input.value = '';
      setFile(null);
    });

    ['dragenter', 'dragover'].forEach(function (name) {
      zone.addEventListener(name, function (event) {
        event.preventDefault();
        zone.classList.add('is-dragover');
      });
    });
    ['dragleave', 'drop'].forEach(function (name) {
      zone.addEventListener(name, function (event) {
        event.preventDefault();
        zone.classList.remove('is-dragover');
      });
    });
    zone.addEventListener('drop', function (event) {
      const file = event.dataTransfer && event.dataTransfer.files[0];
      if (file) setFile(file);
    });

    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (!state.file) return;
      await upload(state.file);
    });
  }

  async function upload(file) {
    const submit = document.getElementById('upload-submit');
    const progress = document.getElementById('upload-progress');
    const bar = document.getElementById('upload-bar');
    const result = document.getElementById('upload-result');

    submit.disabled = true;
    submit.textContent = 'Uploading…';
    progress.classList.add('is-visible');
    bar.style.width = '18%';
    result.hidden = true;

    const body = new FormData();
    body.append('file', file);
    const name = document.getElementById('doc-name').value.trim();
    const description = document.getElementById('doc-description').value.trim();
    const category = document.getElementById('doc-category').value;
    if (name) body.append('name', name);
    if (description) body.append('description', description);
    if (category) body.append('category', category);

    try {
      bar.style.width = '62%';
      const payload = await request('/api/upload', { method: 'POST', body: body });
      bar.style.width = '100%';
      renderUploadResult(result, payload, file);
      toast('ok', 'Upload verified', payload.document.filename + ' is stored in ' + payload.document.storage + ' storage.');
      document.getElementById('file-input').value = '';
      setFile(null);
      document.getElementById('doc-name').value = '';
      document.getElementById('doc-description').value = '';
      await load();
      api.refreshInstance();
    } catch (err) {
      const message = (err.payload && err.payload.message) || err.message;
      result.hidden = false;
      result.className = 'banner banner--error';
      result.textContent = message;
      toast('error', 'Upload rejected', message);
    } finally {
      submit.textContent = 'Upload to S3';
      submit.disabled = !state.file;
      window.setTimeout(function () {
        progress.classList.remove('is-visible');
        bar.style.width = '0';
      }, 700);
    }
  }

  function renderUploadResult(host, payload, file) {
    const doc = payload.document;
    host.hidden = false;
    host.className = 'banner banner--ok';
    host.innerHTML = '';

    const text = el('div');
    const title = el('p');
    title.style.fontWeight = '650';
    title.textContent = 'Stored and verified in ' + doc.storage.toUpperCase() + ' storage';
    text.appendChild(title);
    const detail = el('p', 'tiny');
    detail.style.marginTop = '2px';
    detail.textContent = doc.filename + ' · ' + bytes(doc.size_bytes) + ' · ' + doc.object_key + ' · verified in ' + (payload.elapsed_ms || 0) + ' ms';
    text.appendChild(detail);

    if (doc.url) {
      const link = el('a', 'btn btn-ghost btn-sm');
      link.href = doc.url;
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = 'Open presigned link';
      link.style.marginTop = '8px';
      text.appendChild(link);
    }
    host.appendChild(text);
  }

  /* --- boot --------------------------------------------------------------- */

  document.addEventListener('DOMContentLoaded', function () {
    bindUpload();
    load();
    window.setInterval(load, 8000);
    window.addEventListener('cloudstore:refresh', load);
  });
})();