(() => {
  'use strict';
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const API = '/api';
  const welcomeTemplate = $('#chatWelcome')?.cloneNode(true);
  const state = { active: null, history: [], controller: null, timer: null, busy: false, chatBusy: false, collapsed: false, maxUploadMb: 20 };
  const el = {
    shell: $('#appShell'), welcome: $('#welcomeSection'), processing: $('#processingSection'), results: $('#resultsSection'),
    drop: $('#dropZone'), file: $('#fileInput'), history: $('#historyList'), search: $('#historySearch'),
    url: $('#urlInput'), urlHint: $('#urlHint'), urlBtn: $('#analyzeUrlBtn'), chatMessages: $('#chatMessages'),
    chatInput: $('#chatInput'), send: $('#sendChatBtn'), toast: $('#toastRegion'),
  };

  function toast(message, error = false) {
    const item = document.createElement('div'); item.className = `toast${error ? ' error' : ''}`;
    const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); icon.setAttribute('viewBox', '0 0 24 24');
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path'); path.setAttribute('d', error ? 'M12 3 21 19H3L12 3Zm0 5v5m0 3h.01' : 'm5 12 4 4L19 6');
    icon.append(path); const label = document.createElement('span'); label.textContent = message; item.append(icon, label); el.toast.append(item);
    setTimeout(() => { item.style.opacity = '0'; item.style.transform = 'translateY(6px)'; setTimeout(() => item.remove(), 220); }, 2800);
  }
  function escapeHTML(value) { return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  async function api(path, options = {}) {
    const response = await fetch(`${API}${path}`, options);
    const type = response.headers.get('content-type') || '';
    const data = type.includes('application/json') ? await response.json() : await response.text();
    if (!response.ok) throw new Error((data && data.detail) || `Request failed (${response.status})`);
    return data;
  }
  function setTheme(value) {
    const theme = value === 'light' ? 'light' : 'dark'; document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('synapsedoc-theme', theme); } catch (_) {}
    const meta = $('meta[name="theme-color"]'); if (meta) meta.content = theme === 'dark' ? '#0c0f14' : '#f4f6f9';
  }
  function initTheme() {
    let theme = 'dark'; try { theme = localStorage.getItem('synapsedoc-theme') || 'dark'; } catch (_) {}
    setTheme(theme); $('#themeToggle').addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
  }
  async function checkHealth() {
    const status = $('#engineStatus');
    try {
      const value = await api('/health');
      status.innerHTML = value.llm_enabled
        ? `<span class="status-dot"></span><span>AI engine · ${escapeHTML(value.provider)}</span>`
        : '<span class="status-dot"></span><span>Local ML engine</span>';
      status.classList.toggle('local', !value.llm_enabled);
      state.maxUploadMb = Number(value.max_upload_mb) || 20;
      $('#maxUploadLabel').textContent = state.maxUploadMb;
    } catch (_) { status.innerHTML = '<span class="status-dot"></span><span>API unavailable</span>'; status.classList.add('local'); }
  }
  const typeCode = type => ({pdf:'PDF', image:'IMG', url:'WEB', text:'TXT'}[type] || 'DOC');
  const typeLabel = type => ({pdf:'PDF DOCUMENT', image:'IMAGE / OCR', url:'WEB ARTICLE', text:'TEXT NOTES'}[type] || 'DOCUMENT');
  function dateLabel(value) {
    const date = new Date(value); return Number.isNaN(date.getTime()) ? 'Recently analysed' : new Intl.DateTimeFormat(undefined, {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}).format(date);
  }
  async function loadHistory(query = '') {
    try {
      const suffix = query.trim() ? `?q=${encodeURIComponent(query.trim())}&limit=100` : '?limit=100';
      state.history = await api(`/history${suffix}`); renderHistory();
    } catch (error) { console.warn(error); el.history.innerHTML = '<div class="history-empty">History is unavailable right now.</div>'; }
  }
function renderHistory() {
  const fragment = document.createDocumentFragment();
  $('#historyCount').textContent = state.history.length;

  if (!state.history.length) {
    const empty = document.createElement('div');
    empty.className = 'history-empty';
    empty.textContent = el.search.value.trim()
      ? 'No matching analyses found.'
      : 'Your analyses will appear here.';
    fragment.append(empty);
  } else {
    state.history.forEach(item => {
      const row = document.createElement('div');
      row.className = 'history-item-row';

      // Main document button
      const button = document.createElement('button');
      button.type = 'button';
      button.className = `history-item${state.active?.id === item.id ? ' active' : ''}`;

      const type = document.createElement('span');
      type.className = `history-type-icon ${item.source_type}`;
      type.textContent = typeCode(item.source_type);

      const copy = document.createElement('span');
      copy.className = 'history-item-copy';

      const title = document.createElement('strong');
      title.textContent = item.title;

      const meta = document.createElement('span');
      meta.textContent = `${dateLabel(item.created_at)} · ${item.source_name}`;

      copy.append(title, meta);
      button.append(type, copy);

      button.addEventListener('click', () => openDocument(item.id));

      // Three-dot options button
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'history-item-more';
      more.textContent = '···';
      more.title = 'More options';
      more.setAttribute('aria-label', `More options for ${item.title}`);

      more.addEventListener('click', event => {
        event.stopPropagation();

        const existing = document.querySelector('.history-item-menu');

        if (existing) {
          const sameItem = existing.dataset.documentId === item.id;
          existing.remove();
          if (sameItem) return;
        }

        const menu = document.createElement('div');
        menu.className = 'history-item-menu';
        menu.dataset.documentId = item.id;

        const openAction = document.createElement('button');
        openAction.type = 'button';
        openAction.textContent = 'Open document';
        openAction.addEventListener('click', () => {
          menu.remove();
          openDocument(item.id);
        });

        const deleteAction = document.createElement('button');
        deleteAction.type = 'button';
        deleteAction.className = 'danger';
        deleteAction.textContent = 'Delete document';

        deleteAction.addEventListener('click', async () => {
          menu.remove();

          if (!confirm(`Delete "${item.title}" and its chat history?`)) return;

          try {
            await api(`/documents/${encodeURIComponent(item.id)}`, {
              method: 'DELETE'
            });

            if (state.active?.id === item.id) {
              resetWorkspace();
            }

            await loadHistory(el.search.value);
            toast('Document deleted successfully.');
          } catch (error) {
            toast(error.message || 'Could not delete document.', true);
          }
        });

        menu.append(openAction, deleteAction);
        document.body.append(menu);

        // Position the menu beside the three-dot button
        const rect = more.getBoundingClientRect();
        const menuHeight = menu.offsetHeight;

        menu.style.left = `${Math.max(
          8,
          Math.min(rect.right - menu.offsetWidth, window.innerWidth - menu.offsetWidth - 8)
        )}px`;

        menu.style.top = `${
          rect.bottom + menuHeight + 8 <= window.innerHeight
            ? rect.bottom + 4
            : Math.max(8, rect.top - menuHeight - 4)
        }px`;
      });

      row.append(button, more);
      fragment.append(row);
    });
  }

  el.history.replaceChildren(fragment);
}
  function mode(name) { el.welcome.hidden = name !== 'welcome'; el.processing.hidden = name !== 'processing'; el.results.hidden = name !== 'results'; }
  function cancelTimer() { if (state.timer) clearInterval(state.timer); state.timer = null; }
  function progress(step) {
    const descriptions = [
      'Extracting text, structure, and readable content from your source.',
      'Mapping topics, relationships, and the ideas with the highest signal.',
      'Preparing the summary, key takeaways, and critical details.',
    ];
    $('#processingDescription').textContent = descriptions[step]; $('#progressFill').style.width = [22,57,84][step] + '%';
    $$('.processing-step').forEach((node, index) => { node.classList.toggle('active', index === step); node.classList.toggle('done', index < step); });
  }
  function startProgress(label) {
    cancelTimer(); state.busy = true; state.controller = new AbortController(); mode('processing');
    $('#processingDescription').textContent = label || 'Extracting content from your source.'; progress(0);
    let ticks = 0; state.timer = setInterval(() => { ticks++; if (ticks === 3) progress(1); if (ticks === 7) progress(2); }, 850);
  }
  function finishProgress() {
    cancelTimer(); $('#progressFill').style.width = '100%';
    $$('.processing-step').forEach(node => { node.classList.remove('active'); node.classList.add('done'); });
    state.busy = false; state.controller = null;
  }
  function resetWorkspace() {
    state.controller?.abort(); cancelTimer(); state.busy = false; state.active = null;
    mode('welcome'); $('#breadcrumbTitle').textContent = 'New analysis'; el.url.value = ''; setChatDocument(null); renderHistory();
  }

  function validateFile(file) {
    const ext = file.name.split('.').pop().toLowerCase();
    if (!['pdf','png','jpg','jpeg'].includes(ext)) return 'Only PDF, PNG, JPG, and JPEG files are supported.';
    if (!file.size) return `${file.name} is empty.`;
    if (file.size > state.maxUploadMb * 1024 * 1024) return `${file.name} is larger than the ${state.maxUploadMb} MB upload limit.`;
    return null;
  }
  async function handleFiles(fileList) {
    const files = [...fileList].filter(file => { const problem = validateFile(file); if (problem) toast(problem, true); return !problem; });
    for (const file of files) {
      try { await uploadFile(file); }
      catch (error) {
        if (error.name === 'AbortError') { toast('Analysis cancelled.'); break; }
        toast(error.message || `Could not analyse ${file.name}.`, true); mode(state.active ? 'results' : 'welcome');
      }
    }
  }
  async function uploadFile(file) {
    startProgress(`Preparing ${file.name} for analysis.`);
    const body = new FormData(); body.append('file', file);
    try {
      const document = await api('/analyze/upload', {method:'POST',body,signal:state.controller.signal});
      finishProgress(); activateDocument(document); toast(`${file.name} analysed successfully.`); await loadHistory(el.search.value);
    } catch (error) { finishProgress(); throw error; }
  }
  function validUrl(value) {
    try { const url = new URL(value); return ['http:','https:'].includes(url.protocol) && !!url.hostname; } catch (_) { return false; }
  }
  async function analyseUrl(event) {
    event.preventDefault(); const value = el.url.value.trim(); el.urlHint.classList.remove('error');
    if (!validUrl(value)) { el.urlHint.textContent = 'Enter a valid public URL beginning with https:// or http://.'; el.urlHint.classList.add('error'); el.url.focus(); return; }
    el.urlBtn.disabled = true; el.urlBtn.innerHTML = 'Analysing <span class="button-spinner"></span>';
    startProgress('Fetching the page and extracting its main content.');
    try {
      const document = await api('/analyze/url', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:value}),signal:state.controller.signal});
      finishProgress(); activateDocument(document); toast('Web page analysed successfully.'); await loadHistory(el.search.value);
    } catch (error) {
      finishProgress(); mode(state.active ? 'results' : 'welcome');
      if (error.name === 'AbortError') toast('Analysis cancelled.');
      else { el.urlHint.textContent = error.message || 'Could not analyse this link.'; el.urlHint.classList.add('error'); toast(error.message || 'Could not analyse this link.', true); }
    } finally {
      el.urlBtn.disabled = false; el.urlBtn.innerHTML = 'Analyse link <svg viewBox="0 0 24 24"><path d="M5 12h14m-6-6 6 6-6 6"/></svg>';
    }
  }

  function activateDocument(document) {
    const changed = state.active?.id !== document.id;
    state.active = document; renderResults(document); mode('results');
    $('#breadcrumbTitle').textContent = document.title; setChatDocument(document);
    if (changed) renderChatMessages([]);
    renderHistory(); loadChatHistory(document.id);
  }
  async function openDocument(id) {
    try { const document = await api(`/documents/${encodeURIComponent(id)}`); activateDocument(document); closeMobileSidebar(); }
    catch (error) { toast(error.message || 'Could not open this analysis.', true); }
  }
  function renderResults(doc) {
    // Keep the browser's global `document` available for DOM operations.
    // Naming this argument `document` shadows that global and prevents the
    // result cards from rendering when createDocumentFragment/createElement run.
    if (!doc || !doc.result) throw new Error('The saved analysis is missing its result data.');
    const result = doc.result, metrics = result.metrics;
    $('#resultFileIcon').textContent = typeCode(doc.source_type);
    $('#resultFileIcon').className = `result-file-icon ${doc.source_type}`;
    $('#resultSourceLabel').textContent = typeLabel(doc.source_type);
    $('#resultTitle').textContent = doc.title;
    $('#resultMeta').textContent = `${dateLabel(doc.created_at)} · ${doc.source_name}`;
    $('#executiveSummary').textContent = result.executive_summary;
    $('#timeSavedMetric').textContent = metrics.estimated_time_saved_minutes;
    $('#complexityMetric').textContent = `${metrics.complexity_label} · ${metrics.complexity_score}/10`;
    $('#wordCountMetric').textContent = `${Number(metrics.word_count).toLocaleString()} words`;
    $('#readingTimeMetric').textContent = `${metrics.reading_time_minutes} min`;
    $('#complexityFill').style.width = `${metrics.complexity_score * 10}%`;

    const points = document.createDocumentFragment();
    result.key_points.forEach((point, index) => {
      const row = document.createElement('div'); row.className = 'key-point';
      const rank = document.createElement('span'); rank.className = 'point-rank'; rank.textContent = String(point.rank || index + 1).padStart(2, '0');
      const copy = document.createElement('div'); copy.className = 'point-copy'; copy.textContent = point.text;
      const priority = document.createElement('span'); priority.className = 'point-priority'; priority.textContent = point.importance || 'medium'; copy.append(priority);
      const button = document.createElement('button'); button.type = 'button'; button.className = 'copy-point-btn'; button.title = 'Copy key point'; button.setAttribute('aria-label','Copy key point');
      button.innerHTML = '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/></svg>';
      button.addEventListener('click', () => copyText(point.text, 'Key point copied.'));
      row.append(rank, copy, button); points.append(row);
    });
    $('#keyPointsList').replaceChildren(points); $('#keyPointCount').textContent = `${result.key_points.length} TAKEAWAYS`;

    const actions = document.createDocumentFragment();
    if (!result.action_items.length) {
      const empty = document.createElement('div'); empty.className = 'no-actions';
      empty.textContent = 'No explicit dates, warnings, or tasks were detected in this source.'; actions.append(empty);
    } else result.action_items.forEach(item => {
      const row = document.createElement('div'); row.className = `action-item${item.importance === 'critical' ? ' critical' : ''}${item.type === 'warning' ? ' warning' : ''}`;
      const symbol = document.createElement('span'); symbol.className = 'action-symbol';
      symbol.innerHTML = item.type === 'warning'
        ? '<svg viewBox="0 0 24 24"><path d="M12 3 21 19H3L12 3Z"/><path d="M12 9v4m0 2.5h.01"/></svg>'
        : item.type === 'date'
          ? '<svg viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="16" rx="2"/><path d="M7.5 3v4m9-4v4M3.5 10h17"/></svg>'
          : item.type === 'task'
            ? '<svg viewBox="0 0 24 24"><path d="m5 12 4 4L19 6"/></svg>'
            : '<svg viewBox="0 0 24 24"><path d="M12 3v18M3 12h18"/></svg>';
      const copy = document.createElement('div'); copy.className = 'action-copy';
      const label = document.createElement('span'); label.textContent = `${item.type} · ${item.importance}`;
      const text = document.createElement('div'); text.textContent = item.text; copy.append(label, text); row.append(symbol, copy); actions.append(row);
    });
    $('#actionItemsList').replaceChildren(actions); $('#actionCount').textContent = `${result.action_items.length} DETAILS`;
    const tags = document.createDocumentFragment();
    result.topic_tags.forEach(tag => { const pill = document.createElement('span'); pill.className = 'topic-tag'; pill.textContent = tag; tags.append(pill); });
    $('#topicTags').replaceChildren(tags);
  }

  function buildMarkdown(document) {
    const r = document.result, m = r.metrics;
    return [
      `# ${document.title}`, `> Source: ${document.source_name} · Analysed: ${dateLabel(document.created_at)}`,'',
      '## Executive summary', r.executive_summary,'','## Core key points',
      ...r.key_points.map((p, i) => `${i + 1}. ${p.text}`),'','## Must know / action items',
      ...(r.action_items.length ? r.action_items.map(a => `- **${a.type.toUpperCase()} · ${a.importance}** — ${a.text}`) : ['- No explicit dates, warnings, or tasks were detected.']),
      '','## Topics',r.topic_tags.map(t => `\`${t}\``).join('  '),'','## Reading metrics',
      `- Word count: ${m.word_count.toLocaleString()}`,`- Estimated reading time: ${m.reading_time_minutes} min`,
      `- Estimated time saved: ${m.estimated_time_saved_minutes} min`,`- Complexity: ${m.complexity_label} (${m.complexity_score}/10)`,
      '','_Generated by SynapseDoc. Verify critical details against the original source._',
    ].join('\n');
  }
  async function copyText(text, message = 'Copied!') {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else {
        const temp = document.createElement('textarea'); temp.value = text; temp.style.position = 'fixed'; temp.style.opacity = '0';
        document.body.append(temp); temp.select(); const copied = document.execCommand('copy'); temp.remove(); if (!copied) throw new Error('Clipboard access was denied.');
      }
      toast(message);
    } catch (error) { toast(error.message || 'Could not copy to clipboard.', true); }
  }
  function downloadExport(format) {
    if (!state.active) return;
    const markdown = buildMarkdown(state.active);
    const content = format === 'txt' ? markdown.replace(/^#{1,6}\s/gm,'').replace(/\*\*/g,'').replace(/`/g,'').replace(/^>\s/gm,'') : markdown;
    const blob = new Blob([content], {type:format === 'txt' ? 'text/plain;charset=utf-8' : 'text/markdown;charset=utf-8'});
    const url = URL.createObjectURL(blob), anchor = document.createElement('a');
    const filename = String(state.active.title || 'summary').normalize('NFKD').replace(/[^a-zA-Z0-9-_]+/g,'-').replace(/^-+|-+$/g,'').slice(0,70) || 'summary';
    anchor.href = url; anchor.download = `${filename}-synapsedoc.${format}`; document.body.append(anchor); anchor.click(); anchor.remove(); URL.revokeObjectURL(url);
    $('#exportMenu').hidden = true; toast(`Summary downloaded as .${format}.`);
  }

  function setChatDocument(document) {
    const context = $('#chatContextCard');
    if (!document) {
      $('#chatDocumentName').textContent = 'Select a source to begin'; context.classList.remove('active');
      context.querySelector('strong').textContent = 'No active document';
      context.querySelector('span').textContent = 'Analyse a source to unlock contextual Q&A.';
      el.chatInput.disabled = true; el.send.disabled = true; renderChatMessages([]);
    } else {
      $('#chatDocumentName').textContent = document.title; context.classList.add('active');
      context.querySelector('strong').textContent = document.title;
      context.querySelector('span').textContent = `${typeLabel(document.source_type)} · Answers use this source only`;
      el.chatInput.disabled = false; el.send.disabled = state.chatBusy;
    }
  }
  function renderChatMessages(messages) {
    el.chatMessages.replaceChildren();
    if (!messages.length) {
      const welcome = welcomeTemplate.cloneNode(true); welcome.hidden = false; welcome.id = 'chatWelcome'; el.chatMessages.append(welcome);
      $$('.suggestion-btn', welcome).forEach(button => button.addEventListener('click', () => { el.chatInput.value = button.dataset.question; submitChat(); }));
      return;
    }
    messages.forEach(message => appendChatMessage(message.role, message.content)); el.chatMessages.scrollTop = el.chatMessages.scrollHeight;
  }
  function appendChatMessage(role, content) {
    const wrapper = document.createElement('div'); wrapper.className = `chat-message ${role}`;
    const label = document.createElement('span'); label.className = 'chat-role'; label.textContent = role === 'user' ? 'YOU' : 'SYNAPSEDOC';
    const bubble = document.createElement('div'); bubble.className = 'chat-bubble'; bubble.textContent = content;
    wrapper.append(label, bubble); el.chatMessages.append(wrapper); el.chatMessages.scrollTop = el.chatMessages.scrollHeight; return wrapper;
  }
  function showTyping() {
    const wrapper = document.createElement('div'); wrapper.className = 'chat-message assistant'; wrapper.id = 'chatTypingIndicator';
    const label = document.createElement('span'); label.className = 'chat-role'; label.textContent = 'SYNAPSEDOC';
    const bubble = document.createElement('div'); bubble.className = 'chat-typing'; bubble.innerHTML = '<span></span><span></span><span></span>';
    wrapper.append(label, bubble); el.chatMessages.append(wrapper); el.chatMessages.scrollTop = el.chatMessages.scrollHeight;
  }
  async function loadChatHistory(id) {
    try { const messages = await api(`/documents/${encodeURIComponent(id)}/chat`); if (state.active?.id === id) renderChatMessages(messages); }
    catch (error) { console.warn('Could not load chat history:', error); }
  }
  async function submitChat(event) {
  if (event) event.preventDefault();
  if (!state.active || state.chatBusy) return;

  const question = el.chatInput.value.trim();
  if (question.length < 2) return;

  const documentId = state.active.id;

  state.chatBusy = true;
  el.chatInput.value = '';
  el.chatInput.style.height = 'auto';
  el.send.disabled = true;

  // Display user's message
  $('#chatWelcome')?.remove();
  appendChatMessage('user', question);

  // Display assistant typing indicator
  showTyping();

  try {
    const response = await api(
      `/documents/${encodeURIComponent(documentId)}/chat`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({ question })
      }
    );

    if (state.active?.id !== documentId) return;

    // Remove typing indicator
    $('#chatTypingIndicator')?.remove();

    // Display AI response in a separate assistant bubble
    if (response.answer) {
      appendChatMessage('assistant', response.answer);
    } else {
      appendChatMessage(
        'assistant',
        'Sorry, I could not generate a response.'
      );
    }

  } catch (error) {
    if (state.active?.id === documentId) {
      $('#chatTypingIndicator')?.remove();

      appendChatMessage(
        'assistant',
        `I couldn't complete that request. ${error.message || 'Please try again.'}`
      );
    }
  } finally {
    state.chatBusy = false;
    el.send.disabled = !state.active;

    if (state.active?.id === documentId) {
      el.chatInput.focus();
    }
  }
}

  function openChat() { el.shell.classList.remove('chat-collapsed'); $('#chatToggleBtn').setAttribute('aria-expanded','true'); }
  function closeChat() { el.shell.classList.add('chat-collapsed'); $('#chatToggleBtn').setAttribute('aria-expanded','false'); }
  function openMobileSidebar() { if (matchMedia('(max-width: 680px)').matches) el.shell.classList.add('mobile-sidebar-open'); }
  function closeMobileSidebar() { el.shell.classList.remove('mobile-sidebar-open'); }
  function toggleSidebar() {
    if (matchMedia('(max-width: 680px)').matches) { openMobileSidebar(); return; }
    state.collapsed = !state.collapsed; el.shell.classList.toggle('sidebar-collapsed', state.collapsed);
    const button = $('#sidebarExpandBtn'); button.hidden = !state.collapsed;
    button.setAttribute('aria-label', state.collapsed ? 'Expand sidebar' : 'Collapse sidebar');
    button.title = state.collapsed ? 'Expand sidebar' : 'Collapse sidebar';
  }
  function debounce(fn, delay) { let timer; return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), delay); }; }

  function bindEvents() {
    $('#newAnalysisBtn').addEventListener('click', () => { resetWorkspace(); closeMobileSidebar(); });
  $('#allDocumentsLink').addEventListener('click', async event => {
  event.preventDefault();

  // Clear existing search
  el.search.value = '';

  // Reload all recent documents
  await loadHistory('');

  // Show history from the beginning
  el.history.scrollTop = 0;

  // Expand sidebar if collapsed
  if (state.collapsed) {
    state.collapsed = false;
    el.shell.classList.remove('sidebar-collapsed');
    $('#sidebarExpandBtn').hidden = true;
  }
});
    $('#collapseSidebarBtn').addEventListener('click', toggleSidebar); $('#sidebarExpandBtn').addEventListener('click', toggleSidebar);
    $('#mobileMenuBtn').addEventListener('click', openMobileSidebar); $('#mobileBackdrop').addEventListener('click', closeMobileSidebar);
    $('#chatToggleBtn').addEventListener('click', openChat); $('#closeChatBtn').addEventListener('click', closeChat);

    el.drop.addEventListener('click', event => { if (!event.target.closest('button')) el.file.click(); });
    el.drop.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); el.file.click(); } });
    $('#browseFilesBtn').addEventListener('click', event => { event.stopPropagation(); el.file.click(); });
    el.file.addEventListener('change', () => { handleFiles(el.file.files); el.file.value = ''; });
    ['dragenter','dragover'].forEach(name => el.drop.addEventListener(name, event => { event.preventDefault(); el.drop.classList.add('dragover'); }));
    ['dragleave','drop'].forEach(name => el.drop.addEventListener(name, event => { event.preventDefault(); el.drop.classList.remove('dragover'); }));
    el.drop.addEventListener('drop', event => handleFiles(event.dataTransfer.files));
    $('#urlForm').addEventListener('submit', analyseUrl);
    el.url.addEventListener('input', () => {
      const value = el.url.value.trim(); el.urlHint.classList.remove('error');
      if (!value) el.urlHint.textContent = 'Public articles and text pages work best. Sign-in pages and private links are not supported.';
      else if (validUrl(value)) el.urlHint.textContent = 'URL format looks good. The server will check that the page is public and readable.';
      else { el.urlHint.textContent = 'Enter a valid URL beginning with https:// or http://.'; el.urlHint.classList.add('error'); }
    });
    el.search.addEventListener('input', debounce(() => loadHistory(el.search.value), 220));
    $('#chatForm').addEventListener('submit', submitChat);
    el.chatInput.addEventListener('input', () => {
      el.chatInput.style.height = 'auto'; el.chatInput.style.height = `${Math.min(el.chatInput.scrollHeight,100)}px`;
      el.send.disabled = !state.active || !el.chatInput.value.trim() || state.chatBusy;
    });
    el.chatInput.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submitChat(); } });
    $('#copyMarkdownBtn').addEventListener('click', () => { if (state.active) copyText(buildMarkdown(state.active), 'Summary copied as Markdown.'); });
    $('#downloadMenuBtn').addEventListener('click', event => { event.stopPropagation(); $('#exportMenu').hidden = !$('#exportMenu').hidden; });
    $$('#exportMenu [data-export]').forEach(button => button.addEventListener('click', () => downloadExport(button.dataset.export)));
    document.addEventListener('click', event => {

  if (!event.target.closest('.export-menu-wrap')) {
    $('#exportMenu').hidden = true;
  }

  // Close history options menu when clicking elsewhere
  if (
    !event.target.closest('.history-item-menu') &&
    !event.target.closest('.history-item-more')
  ) {
    document.querySelectorAll('.history-item-menu')
      .forEach(menu => menu.remove());
  }

  if (
    el.shell.classList.contains('mobile-sidebar-open') &&
    !event.target.closest('.sidebar') &&
    !event.target.closest('#mobileMenuBtn')
  ) {
    closeMobileSidebar();
  }
});
    $('#cancelProcessingBtn').addEventListener('click', () => {
      state.controller?.abort(); cancelTimer(); state.busy = false; mode(state.active ? 'results' : 'welcome'); toast('Analysis cancelled.');
    });
    document.addEventListener('keydown', event => {
      const target = event.target, typing = target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target.isContentEditable;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); resetWorkspace(); }
      else if (!typing && event.key === '/') { event.preventDefault(); el.search.focus(); }
      else if (event.key === 'Escape') { $('#exportMenu').hidden = true; closeMobileSidebar(); }
    });
  }

  function initialise() {
    initTheme(); bindEvents(); checkHealth(); loadHistory(); closeChat(); mode('welcome');
  }
  document.addEventListener('DOMContentLoaded', initialise);
})();
