/* Shared browser client for the CloudStore REST API.
 *
 * Every call funnels through request() so error handling, timeouts and toasts
 * behave identically on all pages. No module keeps its own fetch wrapper.
 */
(function () {
  'use strict';

  const TOAST_TTL = 4800;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  async function request(path, options) {
    const config = Object.assign({ headers: {} }, options || {});
    const response = await fetch(path, config);
    let payload = null;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.indexOf('application/json') !== -1) {
      try {
        payload = await response.json();
      } catch (err) {
        payload = null;
      }
    }
    if (!response.ok) {
      const message =
        (payload && (payload.message || payload.error)) ||
        'Request failed with HTTP ' + response.status;
      const error = new Error(message);
      error.status = response.status;
      error.payload = payload;
      throw error;
    }
    return payload;
  }

  function toast(kind, title, text) {
    const stack = document.getElementById('toast-stack');
    if (!stack) return;
    const node = el('div', 'toast toast--' + (kind || 'info'));
    node.setAttribute('role', kind === 'error' ? 'alert' : 'status');

    const body = el('div', 'toast__body');
    body.appendChild(el('p', 'toast__title', title));
    if (text) body.appendChild(el('p', 'toast__text', text));
    node.appendChild(body);

    const close = el('button', 'toast__close', '✕');
    close.type = 'button';
    close.setAttribute('aria-label', 'Dismiss notification');
    close.addEventListener('click', function () {
      node.remove();
    });
    node.appendChild(close);

    stack.appendChild(node);
    window.setTimeout(function () {
      if (node.isConnected) node.remove();
    }, TOAST_TTL);
  }

  function bytes(value) {
    const size = Number(value) || 0;
    if (size < 1024) return size + ' B';
    const units = ['KB', 'MB', 'GB', 'TB'];
    let figure = size / 1024;
    let index = 0;
    while (figure >= 1024 && index < units.length - 1) {
      figure /= 1024;
      index += 1;
    }
    return figure.toFixed(figure >= 10 ? 0 : 1) + ' ' + units[index];
  }

  function relativeTime(iso) {
    if (!iso) return '—';
    const then = new Date(iso);
    if (Number.isNaN(then.getTime())) return iso;
    const seconds = Math.round((Date.now() - then.getTime()) / 1000);
    if (seconds < 45) return 'just now';
    if (seconds < 3600) return Math.round(seconds / 60) + ' min ago';
    if (seconds < 86400) return Math.round(seconds / 3600) + ' h ago';
    if (seconds < 604800) return Math.round(seconds / 86400) + ' d ago';
    return then.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  }

  function dateTime(iso) {
    if (!iso) return '—';
    const then = new Date(iso);
    if (Number.isNaN(then.getTime())) return iso;
    return then.toLocaleString(undefined, {
      year: 'numeric', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit',
    });
  }

  function clock(seconds) {
    const value = Math.max(0, Math.round(Number(seconds) || 0));
    if (value < 60) return value + 's';
    const minutes = Math.floor(value / 60);
    if (minutes < 60) return minutes + 'm ' + (value % 60) + 's';
    return Math.floor(minutes / 60) + 'h ' + (minutes % 60) + 'm';
  }

  function escapeHtml(text) {
    return String(text == null ? '' : text).replace(/[&<>"']/g, function (char) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char];
    });
  }

  function qs(name) {
    return new URLSearchParams(window.location.search).get(name) || '';
  }

  /* Global shell behaviour: mobile drawer, shared refresh button, node card. */
  function initShell() {
    const sidebar = document.getElementById('sidebar');
    const toggle = document.getElementById('menu-toggle');
    const scrim = document.getElementById('drawer-scrim');

    function closeDrawer() {
      if (!sidebar) return;
      sidebar.classList.remove('is-open');
      if (toggle) toggle.setAttribute('aria-expanded', 'false');
      if (scrim) scrim.hidden = true;
    }

    if (toggle && sidebar) {
      toggle.addEventListener('click', function () {
        const open = sidebar.classList.toggle('is-open');
        toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (scrim) scrim.hidden = !open;
      });
    }
    if (scrim) scrim.addEventListener('click', closeDrawer);
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') closeDrawer();
    });

    const refresh = document.getElementById('btn-refresh');
    if (refresh) {
      refresh.addEventListener('click', function () {
        refresh.classList.add('is-busy');
        window.dispatchEvent(new CustomEvent('cloudstore:refresh'));
        window.setTimeout(function () {
          refresh.classList.remove('is-busy');
        }, 900);
      });
    }

    loadInstance();
    window.setInterval(loadInstance, 5000);
  }

  function setChip(state) {
    const chip = document.getElementById('cluster-chip');
    const text = document.getElementById('cluster-chip-text');
    if (!chip) return;
    chip.dataset.state = state;
    if (text) {
      const label = {
        healthy: 'Cluster healthy',
        electing: 'Election in progress',
        degraded: 'Cluster degraded',
        unknown: 'Cluster status',
      }[state] || 'Cluster status';
      text.textContent = label;
    }
  }

  async function loadInstance() {
    try {
      const data = await request('/api/instance');
      const role = document.getElementById('sidebar-role');
      if (role) {
        const leader = data.leader_id ? 'Node ' + data.leader_id : 'no leader';
        role.textContent = data.role === 'leader'
          ? 'Leader · coordinator'
          : 'Follower · leader is ' + leader;
      }
      const leaderEl = document.getElementById('sidebar-leader');
      if (leaderEl) leaderEl.textContent = 'Leader ' + (data.leader_id || '—');
      const termEl = document.getElementById('sidebar-term');
      if (termEl) termEl.textContent = 'Term ' + (data.term == null ? '—' : data.term);

      const badge = document.getElementById('nav-cluster-badge');
      const degraded = data.storage && data.storage.connected === false;
      if (badge) {
        badge.hidden = !degraded;
        if (degraded) badge.textContent = '!';
      }
      if (data.election_state !== 'stable') setChip('electing');
      else if (degraded) setChip('degraded');
      else setChip('healthy');
    } catch (err) {
      setChip('degraded');
      const role = document.getElementById('sidebar-role');
      if (role) role.textContent = 'Node unreachable';
    }
  }

  window.CloudStore = {
    request: request,
    toast: toast,
    bytes: bytes,
    relativeTime: relativeTime,
    dateTime: dateTime,
    clock: clock,
    escapeHtml: escapeHtml,
    qs: qs,
    el: el,
    setChip: setChip,
    refreshInstance: loadInstance,
  };

  document.addEventListener('DOMContentLoaded', initShell);
})();