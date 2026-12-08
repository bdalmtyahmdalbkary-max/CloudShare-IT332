/* Document detail: metadata, presigned access, verification, delete. */
(function () {
  'use strict';

  const api = window.CloudStore;
  const { request, toast, bytes, el, dateTime } = api;
  const docId = window.CLOUDSTORE_DOC_ID;
  const root = document.getElementById('detail-root');

  const TONES = {
    pdf: 'rose', doc: 'blue', docx: 'blue', rtf: 'blue',
    xls: 'green', xlsx: 'green', csv: 'green',
    ppt: 'amber', pptx: 'amber',
    png: 'violet', jpg: 'violet', jpeg: 'violet', webp: 'violet', gif: 'violet', svg: 'violet',
    zip: 'slate', tar: 'slate', gz: 'slate',
  };

  function toneOf(extension) {
    return TONES[String(extension || '').replace('.', '').toLowerCase()] || 'cyan';
  }

  function dl(pairs) {
    const list = el('dl', 'kv');
    pairs.forEach(function (pair) {
      if (pair[1] == null || pair[1] === '') return;
      list.appendChild(el('dt', '', pair[0]));
      const value = el('dd', pair[2] || '', String(pair[1]));
      list.appendChild(value);
    });
    return list;
  }

  function renderFailure(err) {
    root.innerHTML = '';
    const card = el('article', 'card');
    const body = el('div', 'card__body');
    const banner = el('div', 'banner banner--error');
    banner.textContent = err.status === 404
      ? 'No document with this id exists in the shared bucket.'
      : err.message;
    body.appendChild(banner);
    const back = el('a', 'btn btn-ghost btn-sm', 'Back to documents');
    back.href = '/documents';
    back.style.marginTop = '12px';
    body.appendChild(back);
    card.appendChild(body);
    root.appendChild(card);
  }

  function render(doc) {
    root.innerHTML = '';
    const ext = String(doc.extension || '').replace('.', '').toUpperCase();

    const hero = el('article', 'card');
    const heroBody = el('div', 'card__body');
    const heroWrap = el('div', 'doc-hero');

    const badge = el('div', 'doc-hero__badge file-badge--' + toneOf(doc.extension), ext || 'FILE');
    heroWrap.appendChild(badge);

    const bodyWrap = el('div', 'doc-hero__body');
    bodyWrap.appendChild(el('h2', 'doc-hero__title', doc.name || doc.filename));
    bodyWrap.appendChild(el('p', 'doc-hero__sub', doc.filename + ' · ' + doc.size_display + ' · uploaded ' + dateTime(doc.uploaded_at)));
    const tags = el('div', 'toolbar');
    tags.style.marginTop = '8px';
    tags.appendChild(el('span', 'tag tag--brand', doc.category || 'Other'));
    tags.appendChild(el('span', 'tag tag--mono', doc.id));
    tags.appendChild(el('span', 'tag tag--teal', 'Node ' + (doc.uploaded_by_node || '?')));
    bodyWrap.appendChild(tags);
    heroWrap.appendChild(bodyWrap);

    const actions = el('div', 'doc-hero__actions');
    const download = el('a', 'btn btn-primary btn-sm', 'Download');
    download.href = doc.download_url || '#';
    download.target = '_blank';
    download.rel = 'noopener';
    if (!doc.download_url_available) {
      download.setAttribute('aria-disabled', 'true');
      download.style.opacity = '.55';
      download.style.pointerEvents = 'none';
    }
    actions.appendChild(download);

    const view = el('a', 'btn btn-ghost btn-sm', 'Preview');
    view.href = doc.url || '#';
    view.target = '_blank';
    view.rel = 'noopener';
    if (!doc.url_available) {
      view.setAttribute('aria-disabled', 'true');
      view.style.opacity = '.55';
      view.style.pointerEvents = 'none';
    }
    actions.appendChild(view);

    const copy = el('button', 'btn btn-ghost btn-sm', 'Copy link');
    copy.type = 'button';
    copy.addEventListener('click', async function () {
      copy.disabled = true;
      try {
        const payload = await request('/api/documents/' + encodeURIComponent(doc.id) + '/link');
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(payload.url);
        }
        toast('ok', 'Link copied', 'Valid for ' + Math.round(payload.expires_in_seconds / 60) + ' minutes.');
      } catch (err) {
        toast('error', 'Could not create link', err.message);
      } finally {
        copy.disabled = false;
      }
    });
    actions.appendChild(copy);

    const verify = el('button', 'btn btn-ghost btn-sm', 'Verify in storage');
    verify.type = 'button';
    verify.addEventListener('click', function () { runVerify(doc, verify); });
    actions.appendChild(verify);

    const remove = el('button', 'btn btn-ghost btn-sm', 'Delete');
    remove.type = 'button';
    remove.style.color = 'var(--rose)';
    remove.addEventListener('click', function () { runDelete(doc, remove); });
    actions.appendChild(remove);

    bodyWrap.appendChild(actions);
    heroBody.appendChild(heroWrap);
    hero.appendChild(heroBody);
    root.appendChild(hero);

    const grid = el('div', 'grid grid--2');
    grid.style.marginTop = '16px';

    const metaCard = el('article', 'card');
    const metaHead = el('div', 'card__head');
    metaHead.appendChild(el('h2', '', 'Metadata record'));
    metaCard.appendChild(metaHead);
    const metaBody = el('div', 'card__body');
    metaBody.appendChild(dl([
      ['Original filename', doc.filename],
      ['Extension', ext],
      ['MIME type', doc.content_type, 'mono'],
      ['Size', doc.size_display + ' (' + doc.size_bytes.toLocaleString() + ' bytes)'],
      ['Category', doc.category],
      ['Uploaded at', dateTime(doc.uploaded_at)],
      ['Uploaded via node', 'Node ' + (doc.uploaded_by_node || '?')],
      ['Description', doc.description || '—'],
    ]));
    metaCard.appendChild(metaBody);
    grid.appendChild(metaCard);

    const storageCard = el('article', 'card');
    const storageHead = el('div', 'card__head');
    storageHead.appendChild(el('h2', '', 'Storage location'));
    storageCard.appendChild(storageHead);
    const storageBody = el('div', 'card__body');
    storageBody.appendChild(dl([
      ['Location', doc.storage_location, 'mono'],
      ['Bucket', doc.bucket, 'mono'],
      ['Object key', doc.object_key, 'mono'],
      ['ETag', doc.etag, 'mono'],
      ['Encryption', doc.encryption || 'AES256'],
      ['Link expiry', (doc.link_expires_in_seconds || 900) / 60 + ' minutes'],
    ]));
    const linkBox = el('div', 'link-box');
    linkBox.style.marginTop = '12px';
    const input = el('input');
    input.value = doc.url || 'Link unavailable';
    input.readOnly = true;
    input.setAttribute('aria-label', 'Presigned URL');
    linkBox.appendChild(input);
    storageBody.appendChild(linkBox);
    const note = el('p', 'tiny muted', 'Presigned URLs are temporary and grant time-limited read access to a private object.');
    note.style.marginTop = '8px';
    storageBody.appendChild(note);
    storageCard.appendChild(storageBody);
    grid.appendChild(storageCard);

    root.appendChild(grid);

    const verifyCard = el('article', 'card');
    verifyCard.style.marginTop = '16px';
    const verifyHead = el('div', 'card__head');
    verifyHead.appendChild(el('h2', '', 'Storage verification'));
    verifyCard.appendChild(verifyHead);
    const verifyBody = el('div', 'card__body');
    verifyBody.id = 'verify-output';
    verifyBody.appendChild(el('p', 'tiny muted', 'Run an independent read-back to prove the object exists and matches the metadata size.'));
    verifyCard.appendChild(verifyBody);
    root.appendChild(verifyCard);
  }

  async function runVerify(doc, button) {
    const host = document.getElementById('verify-output');
    button.disabled = true;
    host.innerHTML = '<p class="tiny muted">Reading the object back…</p>';
    try {
      const result = await request('/api/documents/' + encodeURIComponent(doc.id) + '/verify');
      host.innerHTML = '';
      const banner = el('div', 'banner ' + (result.size_matches ? 'banner--ok' : 'banner--warn'));
      banner.textContent = result.size_matches
        ? 'Object verified in ' + result.bucket + ' — stored size matches the metadata record.'
        : 'Size mismatch: stored ' + bytes(result.size_bytes) + ' vs metadata ' + bytes(result.metadata_size_bytes) + '.';
      host.appendChild(banner);
      host.appendChild(dl([
        ['Object key', result.object_key, 'mono'],
        ['Stored size', result.size_bytes.toLocaleString() + ' bytes'],
        ['Metadata size', result.metadata_size_bytes.toLocaleString() + ' bytes'],
        ['Encryption', result.encryption || 'AES256'],
        ['ETag', result.etag, 'mono'],
        ['Checked at', dateTime(result.verified_at)],
      ]));
      toast(result.size_matches ? 'ok' : 'info', 'Verification complete', result.size_matches ? 'Object and metadata agree.' : 'Sizes differ.');
    } catch (err) {
      host.innerHTML = '';
      const banner = el('div', 'banner banner--error');
      banner.textContent = err.message;
      host.appendChild(banner);
      toast('error', 'Verification failed', err.message);
    } finally {
      button.disabled = false;
    }
  }

  async function runDelete(doc, button) {
    if (!window.confirm('Delete "' + (doc.name || doc.filename) + '"?\n\nThis removes the stored object and its metadata record.')) return;
    button.disabled = true;
    try {
      await request('/api/documents/' + encodeURIComponent(doc.id), { method: 'DELETE' });
      toast('ok', 'Document deleted', 'Removed from storage.');
      window.location.href = '/documents';
    } catch (err) {
      toast('error', 'Delete failed', err.message);
      button.disabled = false;
    }
  }

  async function load() {
    try {
      const payload = await request('/api/documents/' + encodeURIComponent(docId));
      render(payload.document);
    } catch (err) {
      renderFailure(err);
      toast('error', 'Document unavailable', err.message);
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    load();
    window.addEventListener('cloudstore:refresh', load);
  });
})();