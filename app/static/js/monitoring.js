/* Monitoring page: cluster state, peers, coordination log, live polling. */
(function () {
  'use strict';

  const api = window.CloudStore;
  const { request, toast, el, clock, setChip } = api;

  function setText(id, text) {
    const node = document.getElementById(id);
    if (node) node.textContent = text;
  }

  function renderCluster(cluster) {
    setText('m-leader', cluster.leader_id ? 'Node ' + cluster.leader_id : 'None');
    setText('m-term', cluster.term == null ? '—' : String(cluster.term));
    setText('m-state', capitalise(cluster.election_state || 'stable'));
    setText('m-heartbeat', clock(cluster.heartbeat_age_seconds || 0) + ' ago');

    const tag = document.getElementById('cluster-status-tag');
    if (tag) {
      tag.className = 'tag ' + (cluster.election_state === 'stable' ? 'tag--teal' : 'tag--amber');
      tag.textContent = cluster.alive_members + ' / ' + cluster.total_members + ' nodes online';
    }

    const map = document.getElementById('member-map');
    map.innerHTML = '';
    (cluster.members || []).forEach(function (member, index) {
      if (index > 0) map.appendChild(el('span', 'cluster-link'));
      const tile = el('div', 'node-tile');
      const isLeader = String(member.node_id) === String(cluster.leader_id);
      if (isLeader) tile.classList.add('is-leader');
      if (!member.alive) tile.classList.add('is-down');

      const head = el('div', 'node-tile__head');
      head.appendChild(el('span', 'node-tile__name', 'Node ' + member.node_id + (member.local ? ' · this node' : '')));
      head.appendChild(el('span', 'node-tile__prio', 'P' + (member.priority == null ? '—' : member.priority)));
      tile.appendChild(head);

      const role = el('div', 'node-tile__role ' + (!member.alive ? 'node-tile__role--down' : isLeader ? 'node-tile__role--leader' : 'node-tile__role--follower'));
      role.textContent = !member.alive ? '● failed' : isLeader ? '★ leader' : '○ follower';
      tile.appendChild(role);
      tile.appendChild(el('div', 'node-tile__meta', member.local ? 'container serving this page' : (member.url || '').replace(/^https?:\/\//, '')));
      map.appendChild(tile);
    });

    const note = document.getElementById('split-note');
    if (cluster.split_brain_note) {
      note.style.display = 'flex';
      setText('split-text', cluster.split_brain_note);
    } else {
      note.style.display = 'none';
    }
  }

  function renderPeers(peers) {
    const body = document.getElementById('peer-body');
    body.innerHTML = '';
    if (!peers || !peers.length) {
      const row = el('tr');
      const cell = el('td');
      cell.colSpan = 6;
      cell.style.padding = '16px';
      cell.appendChild(el('p', 'tiny muted', 'This node has no configured peers (single-node mode).'));
      row.appendChild(cell);
      body.appendChild(row);
      return;
    }
    peers.forEach(function (peer) {
      const row = el('tr');
      row.appendChild(el('td', 'mono', peer.node_id || '—'));
      const roleCell = el('td');
      roleCell.appendChild(el('span', 'tag ' + (peer.role === 'leader' ? 'tag--teal' : ''), capitalise(peer.role || 'unknown')));
      row.appendChild(roleCell);
      row.appendChild(el('td', 'num', peer.priority == null ? '—' : 'P' + peer.priority));
      row.appendChild(el('td', 'num', peer.term == null ? '—' : String(peer.term)));
      row.appendChild(el('td', 'nowrap muted', peer.last_seen_seconds_ago == null ? 'never' : clock(peer.last_seen_seconds_ago) + ' ago'));
      const reach = el('td');
      const pill = el('span', 'status-pill' + (peer.reachable ? '' : ' status-pill--bad'));
      pill.appendChild(el('span', 'status-pill__dot'));
      pill.appendChild(document.createTextNode(peer.reachable ? 'yes' : 'no'));
      reach.appendChild(pill);
      row.appendChild(reach);
      body.appendChild(row);
    });
  }

  function renderLog(messages) {
    const body = document.getElementById('log-body');
    setText('log-count', (messages || []).length + ' frames');
    body.innerHTML = '';
    if (!messages || !messages.length) {
      body.appendChild(el('p', 'tiny muted', 'No coordination frames yet.'));
      body.lastChild.style.padding = '16px';
      return;
    }
    messages.forEach(function (frame) {
      const row = el('div', 'log__row');
      const time = new Date((frame.at || 0) * 1000);
      row.appendChild(el('span', 'log__time', time.toLocaleTimeString([], { hour12: false })));

      const kind = String(frame.kind || '').toUpperCase();
      let tone = 'log__kind--heartbeat';
      if (kind === 'ELECTION' || kind === 'ELECTION_TIMEOUT' || kind === 'LEADER_UNKNOWN') tone = 'log__kind--election';
      else if (kind === 'COORDINATOR') tone = 'log__kind--coordinator';
      else if (kind === 'REJECT' || kind === 'HEARTBEAT_TIMEOUT') tone = 'log__kind--error';
      else if (kind === 'BOOT' || kind === 'BOOT_SYNC' || kind === 'BOOT_TAKEOVER') tone = 'log__kind--boot';

      row.appendChild(el('span', 'log__kind ' + tone, kind));

      const text = el('span', 'log__text');
      text.appendChild(el('b', '', frame.sender + ' → ' + frame.recipient));
      text.appendChild(document.createTextNode(' ' + (frame.detail || '')));
      if (frame.term != null) {
        const term = el('span', 'log__term', ' · term ' + frame.term);
        text.appendChild(term);
      }
      row.appendChild(text);
      body.appendChild(row);
    });
  }

  function renderVitals(payload) {
    const heartbeat = payload.heartbeat || {};
    setText('hb-running', heartbeat.running ? 'running' : (heartbeat.interval_seconds ? 'standby (single node)' : 'stopped'));
    setText('hb-interval', (heartbeat.interval_seconds || '—') + ' s');
    setText('hb-timeout', (heartbeat.failure_timeout_seconds || '—') + ' s');
    setText('hb-election', (heartbeat.election_timeout_seconds || '—') + ' s');

    const counters = payload.counters || {};
    setText('hb-requests', counters.requests_handled == null ? '—' : counters.requests_handled);
    setText('hb-uploads', counters.uploads_handled == null ? '—' : counters.uploads_handled);
    setText('hb-uptime', clock(counters.uptime_seconds || 0));

    const storage = payload.storage || {};
    const pill = document.getElementById('storage-pill');
    pill.innerHTML = '';
    const badge = el('span', 'status-pill' + (storage.connected ? '' : ' status-pill--bad'));
    badge.appendChild(el('span', 'status-pill__dot'));
    badge.appendChild(document.createTextNode(storage.connected ? 'connected' : 'unavailable'));
    pill.appendChild(badge);

    setText('storage-bucket', storage.bucket || '—');
    setText('storage-backend', (storage.backend || '—').toUpperCase());
    setText('storage-source', storage.credential_source || '—');

    const summary = payload.summary || {};
    setText('storage-docs', summary.total_documents == null ? '—' : summary.total_documents);
    setText('storage-size', summary.total_display || '—');

    const status = payload.status || 'healthy';
    const tagStatus = document.getElementById('cluster-status-tag');
    if (tagStatus && status === 'degraded') tagStatus.classList.add('tag--rose');
  }

  function capitalise(text) {
    return String(text || '').replace(/^./, function (char) { return char.toUpperCase(); });
  }

  async function load() {
    try {
      const payload = await request('/api/monitoring');
      renderCluster(payload.cluster || {});
      renderPeers((payload.cluster || {}).peers || []);
      renderLog(payload.messages || []);
      renderVitals(payload);

      const caption = document.getElementById('watch-caption');
      if (caption) {
        const updated = new Date((payload.watched_at || Date.now() / 1000) * 1000);
        caption.textContent = 'Live · last poll ' + updated.toLocaleTimeString() + ' · auto-refreshes every 3 s';
      }
      setChip(payload.status === 'healthy' ? 'healthy' : payload.status === 'electing' ? 'electing' : 'degraded');
    } catch (err) {
      toast('error', 'Monitoring unavailable', err.message);
      setChip('degraded');
    }
  }

  function withOperatorToken(path) {
    const token = window.prompt(
      'Operator token required for this action.\n\nPaste ADMIN_TOKEN from the deployment configuration:'
    );
    if (!token) return null;
    return request(path, { method: 'POST', headers: { 'X-Admin-Token': token.trim() } });
  }

  async function seed() {
    const button = document.getElementById('btn-seed');
    button.disabled = true;
    try {
      const pending = withOperatorToken('/api/admin/seed');
      if (!pending) return;
      const payload = await pending;
      toast('ok', 'Archive seeded', payload.message);
      await load();
    } catch (err) {
      toast('error', 'Seed failed', err.message);
    } finally {
      button.disabled = false;
    }
  }

  async function forceElection() {
    const button = document.getElementById('btn-election');
    button.disabled = true;
    try {
      const pending = withOperatorToken('/api/election/start');
      if (!pending) return;
      const payload = await pending;
      toast(payload.success ? 'ok' : 'info', 'Election ' + payload.status,
        'Leader is now node ' + (payload.leader_id || '—') + ' in term ' + payload.term + '.');
      await load();
    } catch (err) {
      if (err.status === 400) {
        toast('info', 'Single-node mode', 'Start the second container to run a real election.');
      } else {
        toast('error', 'Election failed', err.message);
      }
    } finally {
      button.disabled = false;
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.getElementById('btn-seed').addEventListener('click', seed);
    document.getElementById('btn-election').addEventListener('click', forceElection);
    load();
    window.setInterval(load, 3000);
    window.addEventListener('cloudstore:refresh', load);
  });
})();