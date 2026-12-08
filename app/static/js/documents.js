/* Documents page: search, filters, list, quick actions. */
(function () {
  'use strict';

  const api = window.CloudStore;
  const { request, toast, bytes, el, relativeTime } = api;

  const filters = { q: '', category: '', extension: '' };
  let debounce = null;

  function badge(extension) {
    const ext = String(extension || '').replace('.', '').toLowerCase();
    const tones = {
      pdf: 'rose', doc: 'blue', docx: 'blue', rtf: 'blue',
      xls: 'green', xlsx: 'green', csv: 'green',
      ppt: 'amber', pptx: 'amber',
      png: 'violet', jpg: 'violet', jpeg: 'violet', webp: 'violet', gif: 'violet', svg: 'violet',
      zip: 'slate', tar: 'slate', gz: 'slate',
    };
    return el('span', 'file-badge file-badge--' + (tones[ext] || 'cyan'), (ext || 'file').toUpperCase().slice(0, 4));
  }

  function render(documents) {
    const body = document.getElementById('documents-body');
    body.innerHTML = '';
    document.getElementById('result-count').textContent = documents.length + (documents.length === 1 ? ' file' : ' files');

    if (!documents.length) {
      const row = el('tr');
      const cell = el('td');
      cell.colSpan = 7;
      const wrap = el('div', 'empty-state');
      const icon = el('div', 'empty-state__icon', '⌕');
      icon.style.fontSize = '22px';
      wrap.appendChild(icon);
      wrap.appendChild(el('h3', '', filters.q ? 'No documents match those filters' : 'The archive is empty'));
      wrap.appendChild(el('p', '', filters.q
        ? 'Try a different search term or clear the filters.'
        : 'Upload a file from the dashboard and it will appear here from both nodes.'));
      const reset = el('button', 'btn btn-ghost btn-sm', 'Clear filters');
      reset.type = 'button';
      reset.addEventListener('click', resetFilters);
      wrap.appendChild(reset);
      cell.appendChild(wrap);
      row.appendChild(cell);
      body.appendChild(row);
      return;
    }

    documents.forEach(function (doc) {
      const row = el('tr');

      const fileCell = el('td');
      const wrap = el('div', 'cell-file');
      wrap.appendChild(badge(doc.extension));
      const text = el('div', 'cell-file__text');
      const link = el('a', 'cell-file__name', doc.name || doc.filename);
      link.href = '/documents/' + encodeURIComponent(doc.id);
      text.appendChild(link);
      text.appendChild(el('span', 'cell-file__sub', doc.id));
      wrap.appendChild(text);
      fileCell.appendChild(wrap);
      row.appendChild(fileCell);

      const catCell = el('td');
      catCell.appendChild(el('span', 'tag', doc.category || 'Other'));
      row.appendChild(catCell);

      row.appendChild(el('td', 'nowrap muted', (doc.extension || '').replace('.', '').toUpperCase()));
      row.appendChild(el('td', 'num nowrap', doc.size_display || bytes(doc.size_bytes)));
      row.appendChild(el('td', 'nowrap muted', relativeTime(doc.uploaded_at)));

      const nodeCell = el('td', 'nowrap');
      nodeCell.appendChild(el('span', 'tag tag--mono', 'N' + (doc.uploaded_by_node || '?')));
      row.appendChild(nodeCell);

      const actions = el('td');
      const bar = el('div', 'cell-actions');

      const open = el('a', 'btn btn-ghost btn-icon');
      open.href = '/documents/' + encodeURIComponent(doc.id);
      open.title = 'Open details';
      open.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/></svg>';
      bar.appendChild(open);

      const copy = el('button', 'btn btn-ghost btn-icon');
      copy.type = 'button';
      copy.title = 'Copy presigned link';
      copy.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M10 13a5 5 0 0 0 7 0l2-2a5 5 0 0 0-7-7l-1 1"/><path d="M14 11a5 5 0 0 0-7 0l-2 2a5 5 0 0 0 7 7l1-1"/></svg>';
      copy.addEventListener('click', function () { copyLink(doc, copy); });
      bar.appendChild(copy);

      const remove = el('button', 'btn btn-ghost btn-icon');
      remove.type = 'button';
      remove.title = 'Delete document';
      remove.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg>';
      remove.addEventListener('click', function () { removeDoc(doc, remove); });
      bar.appendChild(remove);

      actions.appendChild(bar);
      row.appendChild(actions);
      body.appendChild(row);
    });
  }

  async function copyLink(doc, button) {
    button.disabled = true;
    try {
      const payload = await request('/api/documents/' + encodeURIComponent(doc.id) + '/link');
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(payload.url);
        toast('ok', 'Link copied', 'Expires in ' + Math.round(payload.expires_in_seconds / 60) + ' minutes.');
      } else {
        window.prompt('Presigned link', payload.url);
      }
    } catch (err) {
      toast('error', 'Could not create link', err.message);
    } finally {
      button.disabled = false;
    }
  }

  async function removeDoc(doc, button) {
    const label = doc.name || doc.filename;
    if (!window.confirm('Delete "' + label + '"?\n\nThe stored object and its metadata record are removed.')) return;
    button.disabled = true;
    try {
      await request('/api/documents/' + encodeURIComponent(doc.id), { method: 'DELETE' });
      toast('ok', 'Document deleted', label + ' was removed from storage.');
      await load();
    } catch (err) {
      toast('error', 'Delete failed', err.message);
      button.disabled = false;
    }
  }

  async function load() {
    const params = new URLSearchParams();
    if (filters.q) params.set('q', filters.q);
    if (filters.category) params.set('category', filters.category);
    if (filters.extension) params.set('extension', filters.extension);
    try {
      const payload = await request('/api/documents?' + params.toString());
      render(payload.documents || []);
      const caption = document.getElementById('archive-caption');
      if (caption) {
        caption.textContent = payload.count
          ? 'Showing ' + payload.count + ' stored document' + (payload.count === 1 ? '' : 's') + ' from the shared bucket.'
          : 'Nothing stored yet.';
      }
      await loadSummary();
    } catch (err) {
      toast('error', 'Could not load documents', err.message);
    }
  }

  async function loadSummary() {
    try {
      const payload = await request('/api/stats');
      const summary = payload.summary || {};
      document.getElementById('sum-count').textContent = summary.total_documents || 0;
      document.getElementById('sum-size').textContent = summary.total_display || '0 B';
      const largest = summary.largest_document;
      document.getElementById('sum-largest').textContent = largest
        ? (largest.filename + ' · ' + largest.size_display)
        : '—';
    } catch (err) {
      /* The list already surfaced the failure; the summary is secondary. */
    }
  }

  function resetFilters() {
    filters.q = '';
    filters.category = '';
    filters.extension = '';
    document.getElementById('search').value = '';
    document.getElementById('filter-category').value = '';
    document.getElementById('filter-type').value = '';
    load();
  }

  function syncFromUrl() {
    const category = api.qs('category');
    if (category) {
      filters.category = category;
      document.getElementById('filter-category').value = category;
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.getElementById('search').addEventListener('input', function (event) {
      filters.q = event.target.value.trim();
      window.clearTimeout(debounce);
      debounce = window.setTimeout(load, 260);
    });
    document.getElementById('filter-category').addEventListener('change', function (event) {
      filters.category = event.target.value;
      load();
    });
    document.getElementById('filter-type').addEventListener('change', function (event) {
      filters.extension = event.target.value;
      load();
    });
    document.getElementById('reset-filters').addEventListener('click', resetFilters);

    syncFromUrl();
    load();
    window.addEventListener('cloudstore:refresh', load);
  });
})();