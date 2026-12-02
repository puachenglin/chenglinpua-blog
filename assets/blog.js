/* =============================================================================
   CHENGLIN'S THOUGHTS — CLIENT INTERACTION, BILINGUAL PANEL & LIVE FIRESTORE
   Zero external dependencies · Works offline on pre-rendered pages + live sync
   ============================================================================= */

(() => {
  'use strict';

  const FIREBASE_PROJECT_ID = 'chenglin-pua-blog';
  const FIRESTORE_COLLECTION = 'blog post';
  const SITE_BASE_PATH = '/chenglinpua-blog';
  const THEME_COLORS = { light: '#f8fafc', dark: '#090e1a' };

  function siteBasePath() {
    const p = window.location.pathname;
    return p === SITE_BASE_PATH || p.startsWith(`${SITE_BASE_PATH}/`) ? SITE_BASE_PATH : '';
  }

  function rootPrefix() {
    const attr = document.documentElement.getAttribute('data-root-prefix');
    if (attr !== null) return attr;
    return './';
  }

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  /* 1. LIGHT / DARK THEME (OS-AWARE + EXPLICIT SWITCH) & FONT SCALE -------- */
  function normalizeTheme(raw) {
    if (raw === 'dark' || raw === 'night') return 'dark';
    if (raw === 'light' || raw === 'paper' || raw === 'sepia') return 'light';
    return null;
  }

  function systemTheme() {
    try {
      return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    } catch (_) {
      return 'light';
    }
  }

  function applyTheme(theme, { persist = false } = {}) {
    const valid = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', valid);
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) metaTheme.setAttribute('content', THEME_COLORS[valid]);
    if (persist) {
      try { localStorage.setItem('blog-theme', valid); } catch (_) {}
    }

    document.querySelectorAll('[data-set-theme]').forEach((btn) => {
      const target = btn.getAttribute('data-set-theme');
      const active = target === valid;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', String(active));
    });
  }

  function initTheme() {
    let saved = null;
    try { saved = normalizeTheme(localStorage.getItem('blog-theme')); } catch (_) {}
    applyTheme(saved || systemTheme(), { persist: false });

    document.querySelectorAll('[data-set-theme]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const next = btn.getAttribute('data-set-theme');
        applyTheme(next, { persist: true });
      });
    });

    if (window.matchMedia) {
      const mq = window.matchMedia('(prefers-color-scheme: dark)');
      const onOsChange = (e) => {
        let userSaved = null;
        try { userSaved = normalizeTheme(localStorage.getItem('blog-theme')); } catch (_) {}
        if (!userSaved) applyTheme(e.matches ? 'dark' : 'light', { persist: false });
      };
      if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onOsChange);
      else if (typeof mq.addListener === 'function') mq.addListener(onOsChange);
    }
  }

  function initFontScale() {
    const MIN = 0.88;
    const MAX = 1.24;
    const STEP = 0.08;
    let scale = 1;
    try {
      const stored = parseFloat(localStorage.getItem('blog-font-scale'));
      if (!Number.isNaN(stored) && stored >= MIN && stored <= MAX) scale = stored;
    } catch (_) {}

    const setScale = (val) => {
      scale = Math.min(MAX, Math.max(MIN, Math.round(val * 100) / 100));
      document.documentElement.style.setProperty('--reader-scale', String(scale));
      try { localStorage.setItem('blog-font-scale', String(scale)); } catch (_) {}
    };
    setScale(scale);

    document.querySelectorAll('[data-font-step]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const dir = btn.getAttribute('data-font-step');
        if (dir === 'down') setScale(scale - STEP);
        else if (dir === 'up') setScale(scale + STEP);
        else setScale(1);
      });
    });
  }

  /* 2. SCROLL CHROME (HEADER SHADOW, PROGRESS BAR, RUNNING TITLE) ---------- */
  function initScrollChrome() {
    const siteHeader = document.querySelector('.site-header');
    const readerHeader = document.querySelector('.reader-header');
    const progressBar = document.querySelector('.reading-progress-bar');
    const articleTitle = document.querySelector('.article-title');

    let ticking = false;
    const onScroll = () => {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(() => {
        const y = window.scrollY || 0;
        if (siteHeader) siteHeader.classList.toggle('is-scrolled', y > 10);
        if (readerHeader && articleTitle) {
          const rect = articleTitle.getBoundingClientRect();
          readerHeader.classList.toggle('is-past-title', rect.bottom < 70);
        }
        if (progressBar) {
          const docH = document.documentElement.scrollHeight - window.innerHeight;
          const pct = docH > 0 ? Math.min(100, Math.max(0, (y / docH) * 100)) : 0;
          progressBar.style.width = `${pct.toFixed(2)}%`;
        }
        ticking = false;
      });
    };

    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
  }

  /* 3. BILINGUAL COLLAPSIBLE & DRAGGABLE SIDE PANEL ------------------------ */
  function initBilingualPanel() {
    const workspace = document.querySelector('.reader-workspace');
    const panel = document.querySelector('.translation-panel');
    if (!workspace || !panel) return;

    const toggleBtns = document.querySelectorAll('[data-panel-toggle]');
    const closeBtns = document.querySelectorAll('[data-panel-close]');
    const backdrop = document.querySelector('.panel-backdrop');
    const resizer = document.querySelector('.split-resizer');
    const panelScroll = panel.querySelector('.panel-scroll');
    const syncBtn = panel.querySelector('[data-sync-scroll]');

    let isOpen = false;
    let syncEnabled = true;
    let hoveringPanel = false;

    try {
      const savedRatio = parseFloat(localStorage.getItem('blog-split-left'));
      if (!Number.isNaN(savedRatio) && savedRatio >= 32 && savedRatio <= 68) {
        workspace.style.setProperty('--split-left', `${savedRatio}%`);
      }
      const savedSync = localStorage.getItem('blog-sync-scroll');
      if (savedSync === 'false') syncEnabled = false;
    } catch (_) {}

    const updateSyncUi = () => {
      if (!syncBtn) return;
      syncBtn.setAttribute('aria-pressed', String(syncEnabled));
      syncBtn.title = syncEnabled ? 'Synced scrolling ON (click to pause)' : 'Synced scrolling OFF (click to enable)';
    };
    updateSyncUi();

    if (syncBtn) {
      syncBtn.addEventListener('click', () => {
        syncEnabled = !syncEnabled;
        try { localStorage.setItem('blog-sync-scroll', String(syncEnabled)); } catch (_) {}
        updateSyncUi();
        if (syncEnabled) syncPanelScroll();
      });
    }

    const syncPanelScroll = () => {
      if (!isOpen || !syncEnabled || hoveringPanel || !panelScroll) return;
      if (window.innerWidth < 980) return;
      const articleEl = workspace.querySelector('.primary-pane');
      if (!articleEl) return;
      const rect = articleEl.getBoundingClientRect();
      const totalScrollable = Math.max(1, articleEl.scrollHeight - window.innerHeight * 0.7);
      const passed = Math.max(0, -rect.top);
      const ratio = Math.min(1, passed / totalScrollable);
      const targetMax = Math.max(0, panelScroll.scrollHeight - panelScroll.clientHeight);
      panelScroll.scrollTop = ratio * targetMax;
    };

    const setOpen = (next) => {
      isOpen = Boolean(next);
      workspace.classList.toggle('is-split-open', isOpen);
      document.body.classList.toggle('panel-open', isOpen);
      panel.setAttribute('aria-hidden', String(!isOpen));
      toggleBtns.forEach((btn) => btn.setAttribute('aria-expanded', String(isOpen)));
      if (isOpen) {
        window.requestAnimationFrame(syncPanelScroll);
      }
    };

    toggleBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        const forceOpen = btn.hasAttribute('data-open-only');
        setOpen(forceOpen ? true : !isOpen);
      });
    });

    closeBtns.forEach((btn) => btn.addEventListener('click', () => setOpen(false)));
    if (backdrop) backdrop.addEventListener('click', () => setOpen(false));

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && isOpen) setOpen(false);
      if (e.altKey && (e.key === 't' || e.key === 'T')) {
        e.preventDefault();
        setOpen(!isOpen);
      }
    });

    if (panelScroll) {
      panelScroll.addEventListener('mouseenter', () => { hoveringPanel = true; });
      panelScroll.addEventListener('mouseleave', () => { hoveringPanel = false; });
      panelScroll.addEventListener('touchstart', () => { hoveringPanel = true; }, { passive: true });
    }

    let scrollRaf = false;
    window.addEventListener('scroll', () => {
      if (!isOpen || !syncEnabled || hoveringPanel || scrollRaf) return;
      scrollRaf = true;
      window.requestAnimationFrame(() => {
        syncPanelScroll();
        scrollRaf = false;
      });
    }, { passive: true });

    // Draggable desktop resizer
    if (resizer) {
      let dragging = false;
      const applyRatio = (pct) => {
        const clamped = Math.min(68, Math.max(32, Math.round(pct * 10) / 10));
        workspace.style.setProperty('--split-left', `${clamped}%`);
        try { localStorage.setItem('blog-split-left', String(clamped)); } catch (_) {}
      };

      resizer.addEventListener('pointerdown', (e) => {
        if (window.innerWidth < 980) return;
        dragging = true;
        resizer.classList.add('is-dragging');
        resizer.setPointerCapture(e.pointerId);
        document.body.style.userSelect = 'none';
      });

      resizer.addEventListener('pointermove', (e) => {
        if (!dragging) return;
        const rect = workspace.getBoundingClientRect();
        if (rect.width <= 0) return;
        const pct = ((e.clientX - rect.left) / rect.width) * 100;
        applyRatio(pct);
      });

      const stopDrag = () => {
        if (!dragging) return;
        dragging = false;
        resizer.classList.remove('is-dragging');
        document.body.style.userSelect = '';
      };
      resizer.addEventListener('pointerup', stopDrag);
      resizer.addEventListener('pointercancel', stopDrag);
      resizer.addEventListener('dblclick', () => applyRatio(52));
      resizer.addEventListener('keydown', (e) => {
        const cur = parseFloat(workspace.style.getPropertyValue('--split-left')) || 52;
        if (e.key === 'ArrowLeft') { e.preventDefault(); applyRatio(cur - 3); }
        if (e.key === 'ArrowRight') { e.preventDefault(); applyRatio(cur + 3); }
      });
    }

    // Open automatically if URL hash asks for #side-panel or ?panel=open
    const params = new URLSearchParams(window.location.search);
    if (params.get('panel') === 'open' || window.location.hash === '#side-panel') {
      setOpen(true);
    }

    // Expose hook for dynamic post.html
    window.__blogSetPanelOpen = setOpen;
  }

  /* 4. COPY LINK BUTTON ---------------------------------------------------- */
  function initCopyLinks() {
    document.querySelectorAll('[data-copy-link]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const url = window.location.href;
        const orig = btn.textContent;
        try {
          await navigator.clipboard.writeText(url);
          btn.textContent = 'Link copied';
          setTimeout(() => { btn.textContent = orig; }, 1800);
        } catch (_) {
          window.prompt('Copy article link:', url);
        }
      });
    });
  }

  /* 5. LANGUAGE DETECTION & MARKDOWN PARSER (SHARED WITH DYNAMIC VIEW) ----- */
  function detectLanguage(title = '', content = '') {
    const sample = `${title}\n${content}`;
    const cjk = (sample.match(/[\u3400-\u4dbf\u4e00-\u9fff]/g) || []).length;
    const latinWords = (sample.match(/[A-Za-z]{2,}/g) || []).length;
    if (cjk >= 25 && (latinWords === 0 || cjk / (cjk + latinWords) >= 0.25)) {
      return 'zh';
    }
    return 'en';
  }

  function extractCoverImage(fields, content = '') {
    const candidateKeys = [
      'coverImageUrl', 'coverimageUrl', 'cover_image_url', 'coverImage',
      'coverUrl', 'imageUrl', 'image', 'thumbnailUrl', 'photoUrl'
    ];
    for (const key of candidateKeys) {
      const val = fields[key];
      if (typeof val === 'string' && val.trim()) {
        return resolveImageUrl(val.trim());
      }
    }
    const imgMatch = String(content).match(/!\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)/);
    if (imgMatch && imgMatch[1]) {
      return resolveImageUrl(imgMatch[1].trim());
    }
    return '';
  }

  function resolveImageUrl(raw) {
    if (!raw) return '';
    if (/^(https?:|data:|blob:)/i.test(raw)) return raw;
    if (raw.startsWith('gs://')) {
      const withoutScheme = raw.slice(5);
      const slash = withoutScheme.indexOf('/');
      if (slash > 0) {
        const bucket = withoutScheme.slice(0, slash);
        const objPath = encodeURIComponent(withoutScheme.slice(slash + 1));
        return `https://firebasestorage.googleapis.com/v0/b/${bucket}/o/${objPath}?alt=media`;
      }
    }
    return `${rootPrefix()}${raw.replace(/^\/+/, '')}`;
  }

  function isStandaloneHeadingLine(line) {
    const t = line.trim();
    if (!t || t.length > 96) return false;
    if (/^(![\[#]|[-*+]\s|\d+\.\s|>\s|```)/.test(t)) return false;
    if (/[.?!。？！;；,，:：]$/.test(t)) return false;
    const isZh = /[\u4e00-\u9fff]/.test(t);
    if (isZh) return t.length >= 2 && t.length <= 28;
    const words = t.split(/\s+/).filter(Boolean);
    return words.length >= 2 && words.length <= 11;
  }

  function renderInlineMarkdown(text) {
    let out = escapeHtml(text);
    // Inline code
    out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
    // Images inside line
    out = out.replace(/!\[([^\]]*)\]\((https?:\/\/[^)\s]+)\)/g, '<img src="$2" alt="$1" loading="lazy">');
    // YouTube link
    out = out.replace(
      /\[([^\]]*)\]\((https?:\/\/(?:www\.)?(?:youtube\.com\/watch\?v=|youtu\.be\/)([A-Za-z0-9_-]{6,})[^)]*)\)/g,
      '<div class="video-embed"><iframe src="https://www.youtube.com/embed/$3" title="$1" allowfullscreen loading="lazy"></iframe></div>'
    );
    // Links
    out = out.replace(
      /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    // Bold & Italic
    out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    out = out.replace(/__([^_]+)__/g, '<strong>$1</strong>');
    out = out.replace(/(?<!\*)\*([^*\n]+)\*(?!\*)/g, '<em>$1</em>');
    return out;
  }

  function renderMarkdown(rawContent, { lang = 'en', dedupeCoverUrl = '' } = {}) {
    const normalized = String(rawContent || '').replace(/\r\n/g, '\n').trim();
    if (!normalized) return { html: '<p>No article content is available yet.</p>', headings: [] };

    // Split into logical blocks, separating standalone image lines & standalone subheadings
    const rawBlocks = normalized.split(/\n\s*\n/);
    const blocks = [];
    for (const rawBlock of rawBlocks) {
      const lines = rawBlock.split('\n').map((l) => l.trim()).filter(Boolean);
      if (!lines.length) continue;

      // Group consecutive lines while splitting standalone image lines and standalone headings
      let buf = [];
      const flushBuf = () => {
        if (buf.length) {
          blocks.push(buf.join('\n'));
          buf = [];
        }
      };

      for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        const isImg = /^!\[[^\]]*\]\([^)]+\)$/.test(line);
        const isHashHeading = /^#{1,4}\s+/.test(line);
        const isBoldHeading = /^\*\*[^*]+\*\*$/.test(line) && line.length < 100;
        const isPlainSubhead =
          lines.length > 1 &&
          i < lines.length - 1 &&
          isStandaloneHeadingLine(line) &&
          lines[i + 1].length > line.length;

        if (isImg || isHashHeading || isBoldHeading || isPlainSubhead) {
          flushBuf();
          blocks.push(line);
        } else {
          buf.push(line);
        }
      }
      flushBuf();
    }

    const htmlParts = [];
    const headings = [];
    let dropcapApplied = false;
    let firstBlock = true;

    for (const block of blocks) {
      const trimmed = block.trim();
      if (!trimmed) continue;

      // Standalone image
      const imgMatch = trimmed.match(/^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)$/);
      if (imgMatch) {
        const alt = imgMatch[1].trim();
        const url = resolveImageUrl(imgMatch[2].trim());
        const caption = imgMatch[3] ? imgMatch[3].trim() : alt;
        if (firstBlock && dedupeCoverUrl && url === dedupeCoverUrl) {
          firstBlock = false;
          continue;
        }
        firstBlock = false;
        htmlParts.push(
          `<figure><img src="${escapeHtml(url)}" alt="${escapeHtml(alt || 'Article illustration')}" loading="lazy">${
            caption ? `<figcaption>${escapeHtml(caption)}</figcaption>` : ''
          }</figure>`
        );
        continue;
      }
      firstBlock = false;

      // Horizontal rule
      if (/^([-*_])\1{2,}$/.test(trimmed)) {
        htmlParts.push('<hr>');
        continue;
      }

      // Markdown headings
      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        const level = Math.min(3, Math.max(2, hMatch[1].length));
        const text = hMatch[2].trim();
        const id = `sec-${headings.length + 1}`;
        headings.push({ id, text, level });
        htmlParts.push(`<h${level} id="${id}">${renderInlineMarkdown(text)}</h${level}>`);
        continue;
      }

      // Standalone bold line or short standalone subtitle line
      const boldOnly = trimmed.match(/^\*\*([^*]+)\*\*$/);
      if (boldOnly && boldOnly[1].trim().length < 96 && !/[.?!。？！]$/.test(boldOnly[1].trim())) {
        const text = boldOnly[1].trim();
        const id = `sec-${headings.length + 1}`;
        headings.push({ id, text, level: 2 });
        htmlParts.push(`<h2 id="${id}">${escapeHtml(text)}</h2>`);
        continue;
      }

      if (!trimmed.includes('\n') && isStandaloneHeadingLine(trimmed)) {
        const id = `sec-${headings.length + 1}`;
        headings.push({ id, text: trimmed, level: 2 });
        htmlParts.push(`<h2 id="${id}">${renderInlineMarkdown(trimmed)}</h2>`);
        continue;
      }

      // Blockquote
      if (trimmed.split('\n').every((l) => l.startsWith('>'))) {
        const q = trimmed.split('\n').map((l) => l.replace(/^>\s?/, '')).join('<br>');
        htmlParts.push(`<blockquote><p>${renderInlineMarkdown(q)}</p></blockquote>`);
        continue;
      }

      // Unordered list
      if (trimmed.split('\n').every((l) => /^[-*+]\s+/.test(l))) {
        const items = trimmed.split('\n').map((l) => `<li>${renderInlineMarkdown(l.replace(/^[-*+]\s+/, ''))}</li>`).join('');
        htmlParts.push(`<ul>${items}</ul>`);
        continue;
      }

      // Ordered list
      if (trimmed.split('\n').every((l) => /^\d+\.\s+/.test(l))) {
        const items = trimmed.split('\n').map((l) => `<li>${renderInlineMarkdown(l.replace(/^\d+\.\s+/, ''))}</li>`).join('');
        htmlParts.push(`<ol>${items}</ol>`);
        continue;
      }

      // Regular paragraph
      const paraHtml = trimmed.split('\n').map(renderInlineMarkdown).join('<br>');
      const plainStart = trimmed.replace(/^["'“‘(\[]+/, '');
      const canDropcap = !dropcapApplied && lang === 'en' && /^[A-Za-z]/.test(plainStart) && trimmed.length > 90;
      if (canDropcap) {
        dropcapApplied = true;
        htmlParts.push(`<p class="has-dropcap">${paraHtml}</p>`);
      } else {
        htmlParts.push(`<p>${paraHtml}</p>`);
      }
    }

    return { html: htmlParts.join('\n'), headings };
  }

  /* 6. FIRESTORE REST API HELPER ------------------------------------------- */
  function parseFirestoreValue(val) {
    if (!val || typeof val !== 'object') return null;
    if ('stringValue' in val) return val.stringValue;
    if ('integerValue' in val) return Number(val.integerValue);
    if ('doubleValue' in val) return Number(val.doubleValue);
    if ('booleanValue' in val) return Boolean(val.booleanValue);
    if ('timestampValue' in val) return val.timestampValue;
    if ('arrayValue' in val) return (val.arrayValue.values || []).map(parseFirestoreValue);
    if ('mapValue' in val) {
      const out = {};
      for (const [k, v] of Object.entries(val.mapValue.fields || {})) {
        out[k] = parseFirestoreValue(v);
      }
      return out;
    }
    return null;
  }

  function parseFirestoreDoc(docObj) {
    const id = docObj.name.split('/').pop();
    const fields = {};
    for (const [k, v] of Object.entries(docObj.fields || {})) {
      fields[k] = parseFirestoreValue(v);
    }
    return { id, ...fields };
  }

  async function fetchAllFirestorePosts() {
    const base = `https://firestore.googleapis.com/v1/projects/${FIREBASE_PROJECT_ID}/databases/(default)/documents/${encodeURIComponent(FIRESTORE_COLLECTION)}`;
    const docs = [];
    let pageToken = '';
    for (let i = 0; i < 10; i++) {
      const url = pageToken ? `${base}?pageSize=100&pageToken=${encodeURIComponent(pageToken)}` : `${base}?pageSize=100`;
      const res = await fetch(url);
      if (!res.ok) throw new Error(`Firestore HTTP ${res.status}`);
      const json = await res.json();
      for (const d of json.documents || []) docs.push(parseFirestoreDoc(d));
      if (!json.nextPageToken) break;
      pageToken = json.nextPageToken;
    }
    return docs.sort((a, b) => new Date(b.publishDate || 0) - new Date(a.publishDate || 0));
  }

  async function fetchSingleFirestorePost(postId) {
    const url = `https://firestore.googleapis.com/v1/projects/${FIREBASE_PROJECT_ID}/databases/(default)/documents/${encodeURIComponent(FIRESTORE_COLLECTION)}/${encodeURIComponent(postId)}`;
    const res = await fetch(url);
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(`Firestore HTTP ${res.status}`);
    return parseFirestoreDoc(await res.json());
  }

  /* 7. HOMEPAGE & ABOUT: LANGUAGE TOGGLE, SEARCH & LIVE NEW POSTS ---------- */
  function initBrowseLangToggle() {
    const browseBtns = document.querySelectorAll('[data-browse-btn]');
    if (!browseBtns.length) return;

    const setBrowseLang = (lang) => {
      const chosen = lang === 'zh' ? 'zh' : 'en';
      document.body.setAttribute('data-browse-lang', chosen);
      try { localStorage.setItem('blog-browse-lang', chosen); } catch (_) {}
      browseBtns.forEach((b) => {
        const active = b.getAttribute('data-browse-btn') === chosen;
        b.classList.toggle('is-active', active);
        b.setAttribute('aria-pressed', String(active));
      });
    };

    try {
      const savedLang = localStorage.getItem('blog-browse-lang');
      if (savedLang === 'zh') setBrowseLang('zh');
    } catch (_) {}

    browseBtns.forEach((btn) => {
      btn.addEventListener('click', () => setBrowseLang(btn.getAttribute('data-browse-btn')));
    });
  }

  function initHomePage() {
    if (document.body.getAttribute('data-page') !== 'home') return;

    const searchInput = document.getElementById('essay-search');
    const clearBtn = document.getElementById('essay-search-clear');
    const archiveList = document.getElementById('archive-list');
    const emptyState = document.getElementById('archive-empty');
    const countLabel = document.getElementById('archive-count');

    // Live keyword search across English + Chinese titles & excerpts
    const runFilter = () => {
      if (!archiveList) return;
      const q = (searchInput ? searchInput.value : '').trim().toLowerCase();
      if (clearBtn) clearBtn.hidden = !q;
      const items = archiveList.querySelectorAll('.archive-item');
      let shown = 0;
      items.forEach((item) => {
        const hay = (item.getAttribute('data-search') || item.textContent || '').toLowerCase();
        const match = !q || hay.includes(q);
        item.hidden = !match;
        if (match) shown++;
      });
      if (emptyState) emptyState.hidden = shown > 0;
      if (countLabel) {
        countLabel.textContent = q ? `${shown} of ${items.length} essays matching "${searchInput.value.trim()}"` : `${items.length} essays`;
      }
    };

    if (searchInput) searchInput.addEventListener('input', runFilter);
    if (clearBtn) {
      clearBtn.addEventListener('click', () => {
        searchInput.value = '';
        runFilter();
        searchInput.focus();
      });
    }

    // Quietly check Firestore for any newly published articles not yet pre-rendered
    if (archiveList) {
      const existingIds = new Set(
        Array.from(archiveList.querySelectorAll('[data-post-id]')).map((el) => el.getAttribute('data-post-id'))
      );

      fetchAllFirestorePosts()
        .then((posts) => {
          const brandNew = posts.filter((p) => !existingIds.has(p.id));
          if (!brandNew.length) return;
          const frag = document.createDocumentFragment();
          for (const post of brandNew) {
            const lang = detectLanguage(post.title, post.content);
            const cover = extractCoverImage(post, post.content);
            const dt = post.publishDate
              ? new Date(post.publishDate).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' })
              : 'Recently published';
            const excerpt = (post.description || '').trim() ||
              String(post.content || '').replace(/!\[[^\]]*\]\([^)]+\)/g, '').replace(/\s+/g, ' ').trim().slice(0, 180) + '…';
            const href = `./post.html?id=${encodeURIComponent(post.id)}`;

            const art = document.createElement('article');
            art.className = 'archive-item';
            art.setAttribute('data-post-id', post.id);
            art.setAttribute('data-search', `${post.title || ''} ${excerpt}`);
            art.innerHTML = `
              <div class="archive-date-col">
                <time class="archive-date">${escapeHtml(dt)}</time>
                <span class="badge badge-live">New</span>
              </div>
              <div class="archive-main">
                <h3><a href="${href}">${escapeHtml(post.title || 'Untitled essay')}</a></h3>
                <p class="archive-excerpt">${escapeHtml(excerpt)}</p>
                <div class="archive-actions">
                  <a class="action-link" href="${href}">Read &rarr;</a>
                  ${post.newspaperUrl ? `<a class="action-link pub" href="${escapeHtml(post.newspaperUrl)}" target="_blank" rel="noopener noreferrer">Original Publication &#8599;</a>` : ''}
                </div>
              </div>
              ${cover ? `<a class="archive-thumb" href="${href}"><img src="${escapeHtml(cover)}" alt="${escapeHtml(post.title || 'Cover')}" loading="lazy"></a>` : ''}
            `;
            frag.appendChild(art);
          }
          archiveList.prepend(frag);
          runFilter();
        })
        .catch(() => {
          // Offline or blocked: static pre-rendered homepage already displays all synced posts
        });
    }
  }

  /* 8. DYNAMIC ARTICLE READER (post.html?id=...) + BYOK LIVE TRANSLATION --- */
  async function callBrowserLlmTranslate({ provider, baseUrl, model, apiKey, sourceLang, targetLang, title, description, content }) {
    const targetName = targetLang === 'zh' ? 'Simplified Chinese (简体中文)' : 'natural, idiomatic literary English';
    const sourceName = sourceLang === 'zh' ? 'Chinese' : 'English';
    const systemPrompt =
      `You are an accomplished bilingual literary & journalistic translator specializing in essays on science, technology, geopolitics, and society. ` +
      `Translate the article from ${sourceName} into ${targetName}. ` +
      `Preserve the author's tone, nuance, Markdown formatting, paragraph breaks, headings, and any ![...](...) image URLs verbatim. ` +
      `Return ONLY valid JSON with exact keys: "title", "description", "content". Do not wrap in code fences.`;

    const userPayload = JSON.stringify({ title, description, content });

    if (provider === 'gemini') {
      const endpoint = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model || 'gemini-2.5-flash')}:generateContent?key=${encodeURIComponent(apiKey)}`;
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          systemInstruction: { parts: [{ text: systemPrompt }] },
          contents: [{ role: 'user', parts: [{ text: userPayload }] }],
          generationConfig: { responseMimeType: 'application/json', temperature: 0.25 }
        })
      });
      if (!res.ok) throw new Error(`Gemini API HTTP ${res.status}`);
      const data = await res.json();
      const text = data.candidates?.[0]?.content?.parts?.[0]?.text || '';
      return JSON.parse(text.replace(/^```json\s*|\s*```$/g, '').trim());
    }

    // OpenAI-compatible (Alibaba DashScope, Paratera, DeepSeek, OpenAI, OpenRouter)
    const cleanBase = (baseUrl || 'https://dashscope.aliyuncs.com/compatible-mode/v1').replace(/\/+$/, '');
    const body = {
      model: model || 'qwen3.7-plus',
      temperature: 0.25,
      messages: [
        { role: 'system', content: systemPrompt },
        { role: 'user', content: userPayload }
      ]
    };
    if (cleanBase.includes('dashscope.aliyuncs.com')) {
      body.enable_thinking = false;
    }

    const res = await fetch(`${cleanBase}/chat/completions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${apiKey}`
      },
      body: JSON.stringify(body)
    });
    if (!res.ok) throw new Error(`LLM API HTTP ${res.status}`);
    const data = await res.json();
    const raw = data.choices?.[0]?.message?.content || '';
    const cleaned = raw.replace(/^```(?:json)?\s*|\s*```$/g, '').trim();
    return JSON.parse(cleaned);
  }

  function mountByokTranslator(panelScrollEl, post, sourceLang, targetLang, onTranslated) {
    const targetLabel = targetLang === 'zh' ? '简体中文' : 'English';
    panelScrollEl.innerHTML = `
      <div class="byok-box">
        <h3>${targetLang === 'zh' ? '尚未预生成中文译文' : 'English translation not yet synced'}</h3>
        <p>
          This newly uploaded Firebase essay has not been synced by GitHub Actions yet.
          You can wait for the scheduled sync (or run <code>sync-blog.bat</code>), or translate it right now in your browser using your own LLM API key (stored only in this tab’s session, never sent to GitHub).
        </p>
        <form class="byok-form" id="byok-form">
          <label>
            Provider
            <select id="byok-provider">
              <option value="openai_compatible">OpenAI-Compatible (DashScope / Paratera / DeepSeek / OpenAI)</option>
              <option value="gemini">Google Gemini</option>
            </select>
          </label>
          <label id="byok-url-wrap">
            API Base URL
            <input id="byok-base-url" type="url" value="https://dashscope.aliyuncs.com/compatible-mode/v1" placeholder="https://api.openai.com/v1">
          </label>
          <label>
            Model ID
            <input id="byok-model" type="text" value="qwen3.7-plus" placeholder="qwen3.7-plus / Kimi-K2.6 / gpt-4o-mini / gemini-2.5-flash">
          </label>
          <label>
            API Key (kept only in this browser session)
            <input id="byok-key" type="password" autocomplete="off" placeholder="sk-... or AIza...">
          </label>
          <button type="submit" class="byok-btn" id="byok-submit">Translate to ${escapeHtml(targetLabel)}</button>
          <p class="byok-status" id="byok-status" role="status"></p>
        </form>
      </div>
    `;

    const form = panelScrollEl.querySelector('#byok-form');
    const providerEl = panelScrollEl.querySelector('#byok-provider');
    const urlWrap = panelScrollEl.querySelector('#byok-url-wrap');
    const baseUrlEl = panelScrollEl.querySelector('#byok-base-url');
    const modelEl = panelScrollEl.querySelector('#byok-model');
    const keyEl = panelScrollEl.querySelector('#byok-key');
    const submitBtn = panelScrollEl.querySelector('#byok-submit');
    const statusEl = panelScrollEl.querySelector('#byok-status');

    try {
      const savedProvider = sessionStorage.getItem('byok-provider');
      const savedBase = sessionStorage.getItem('byok-base-url');
      const savedModel = sessionStorage.getItem('byok-model');
      const savedKey = sessionStorage.getItem('byok-key');
      if (savedProvider) providerEl.value = savedProvider;
      if (savedBase) baseUrlEl.value = savedBase;
      if (savedModel) modelEl.value = savedModel;
      if (savedKey) keyEl.value = savedKey;
    } catch (_) {}

    const syncProviderUi = () => {
      const isGem = providerEl.value === 'gemini';
      urlWrap.hidden = isGem;
      if (isGem && modelEl.value === 'qwen3.7-plus') modelEl.value = 'gemini-2.5-flash';
      if (!isGem && modelEl.value === 'gemini-2.5-flash') modelEl.value = 'qwen3.7-plus';
    };
    providerEl.addEventListener('change', syncProviderUi);
    syncProviderUi();

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const apiKey = keyEl.value.trim();
      if (!apiKey) {
        statusEl.textContent = 'Please enter your API key first.';
        return;
      }
      try {
        sessionStorage.setItem('byok-provider', providerEl.value);
        sessionStorage.setItem('byok-base-url', baseUrlEl.value.trim());
        sessionStorage.setItem('byok-model', modelEl.value.trim());
        sessionStorage.setItem('byok-key', apiKey);
      } catch (_) {}

      submitBtn.disabled = true;
      statusEl.textContent = `Translating into ${targetLabel}…`;
      try {
        const translated = await callBrowserLlmTranslate({
          provider: providerEl.value,
          baseUrl: baseUrlEl.value.trim(),
          model: modelEl.value.trim(),
          apiKey,
          sourceLang,
          targetLang,
          title: post.title || '',
          description: post.description || '',
          content: post.content || ''
        });
        onTranslated(translated, modelEl.value.trim());
      } catch (err) {
        statusEl.textContent = `Translation failed (${err.message}). Note: some API providers restrict direct browser CORS; running sync-blog.bat or GitHub Actions works with every provider.`;
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  async function initDynamicPostPage() {
    if (document.body.getAttribute('data-page') !== 'dynamic-post') return;

    const params = new URLSearchParams(window.location.search);
    let postId = params.get('id');
    if (!postId) {
      const segs = window.location.pathname.split('/').filter(Boolean);
      const idx = segs.indexOf('posts');
      if (idx !== -1 && segs[idx + 1]) postId = decodeURIComponent(segs[idx + 1]);
    }

    const mainTarget = document.getElementById('dynamic-article-root');
    const panelScroll = document.getElementById('panel-scroll-body');
    const runningTitle = document.getElementById('reader-running-title');
    const toggleLabel = document.getElementById('panel-toggle-label');
    const floatTab = document.getElementById('floating-lang-tab');
    const panelBadge = document.getElementById('panel-lang-pill');
    const panelSubmeta = document.getElementById('panel-submeta');
    const panelFullLink = document.getElementById('panel-full-link');

    if (!postId) {
      mainTarget.innerHTML = '<div class="empty-search">Article ID is missing. <a href="./index.html">Return to all essays</a>.</div>';
      return;
    }

    try {
      // If a static pre-rendered SEO page already exists for this post ID, redirect seamlessly
      const postsIndex = await fetch('./data/posts-index.json').then((r) => (r.ok ? r.json() : [])).catch(() => []);
      if (Array.isArray(postsIndex) && postsIndex.some((entry) => entry && entry.id === postId)) {
        window.location.replace(`./posts/${encodeURIComponent(postId)}/`);
        return;
      }

      const [post, translationsMap] = await Promise.all([
        fetchSingleFirestorePost(postId),
        fetch('./data/translations.json').then((r) => (r.ok ? r.json() : {})).catch(() => ({}))
      ]);

      if (!post) {
        mainTarget.innerHTML = '<div class="empty-search">Sorry, we could not find an essay with that ID. <a href="./index.html">Return to all essays</a>.</div>';
        return;
      }

      const sourceLang = (post.lang === 'zh' || post.lang === 'en') ? post.lang : detectLanguage(post.title, post.content);
      const targetLang = sourceLang === 'zh' ? 'en' : 'zh';
      const coverUrl = extractCoverImage(post, post.content);
      const pubDate = post.publishDate ? new Date(post.publishDate) : null;
      const readableDate = pubDate
        ? pubDate.toLocaleDateString(sourceLang === 'zh' ? 'zh-CN' : 'en-US', { year: 'numeric', month: 'long', day: 'numeric' })
        : '';

      const description = (post.description || '').trim() ||
        String(post.content || '').replace(/!\[[^\]]*\]\([^)]+\)/g, '').replace(/\s+/g, ' ').trim().slice(0, 180) + '…';

      // Update SEO meta tags dynamically for brand-new unsynced Firebase posts
      document.documentElement.lang = sourceLang === 'zh' ? 'zh-Hans' : 'en';
      document.title = `${post.title || 'Essay'} | Chenglin’s Thoughts`;
      const metaRobots = document.querySelector('meta[name="robots"]');
      if (metaRobots) metaRobots.setAttribute('content', 'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1');
      const metaDesc = document.querySelector('meta[name="description"]');
      if (metaDesc) metaDesc.setAttribute('content', description);
      const canonical = document.querySelector('link[rel="canonical"]');
      if (canonical) {
        canonical.setAttribute('href', `https://puachenglin.github.io/chenglinpua-blog/posts/${encodeURIComponent(postId)}/`);
      }

      const { html, headings } = renderMarkdown(post.content || '', { lang: sourceLang, dedupeCoverUrl: coverUrl });
      const words = sourceLang === 'zh'
        ? (String(post.content || '').match(/[\u4e00-\u9fff]/g) || []).length
        : (String(post.content || '').split(/\s+/).filter(Boolean).length);
      const readMin = Math.max(1, Math.round(words / (sourceLang === 'zh' ? 380 : 220)));

      if (runningTitle) runningTitle.textContent = post.title || '';
      if (toggleLabel) toggleLabel.textContent = targetLang === 'zh' ? '中文' : 'English';
      if (floatTab) floatTab.textContent = targetLang === 'zh' ? '中文' : 'English';
      if (panelBadge) panelBadge.textContent = targetLang === 'zh' ? '简体中文' : 'English';

      const tocHtml = headings.length >= 2
        ? `<details class="article-toc" open><summary>${sourceLang === 'zh' ? '文章目录' : 'In this essay'}</summary><ol>${
            headings.map((h) => `<li><a href="#${h.id}">${escapeHtml(h.text)}</a></li>`).join('')
          }</ol></details>`
        : '';

      mainTarget.innerHTML = `
        <article class="${sourceLang === 'zh' ? 'lang-zh' : 'lang-en'}">
          <header class="article-header">
            ${post.newspaperUrl ? `<div class="article-tags"><a class="badge badge-pub" href="${escapeHtml(post.newspaperUrl)}" target="_blank" rel="noopener noreferrer" style="text-decoration:none">Original Publication &#8599;</a></div>` : ''}
            <h1 class="article-title">${escapeHtml(post.title || 'Untitled essay')}</h1>
            <div class="article-byline">
              <div class="byline-left">
                <a class="byline-author" href="./about/">Chenglin Pua</a>
                ${readableDate ? `<span class="byline-dot">&middot;</span><time datetime="${escapeHtml(post.publishDate || '')}">${escapeHtml(readableDate)}</time>` : ''}
                <span class="byline-dot">&middot;</span>
                <span>${readMin} min read</span>
              </div>
            </div>
          </header>
          ${coverUrl ? `<figure class="article-hero-figure"><img src="${escapeHtml(coverUrl)}" alt="${escapeHtml(post.title || 'Cover image')}" onerror="this.onerror=null;this.src='./photo/fallback-cover.svg'"></figure>` : ''}
          ${description ? `<div class="article-summary"><span class="article-summary-label">${sourceLang === 'zh' ? '摘要' : 'Summary'}</span><p>${escapeHtml(description)}</p></div>` : ''}
          ${tocHtml}
          <div class="article-prose ${sourceLang === 'zh' ? 'lang-zh' : 'lang-en'}">${html}</div>
        </article>
      `;

      const inlineBtn = mainTarget.querySelector('[data-open-side-inline]');
      if (inlineBtn) inlineBtn.addEventListener('click', () => window.__blogSetPanelOpen?.(true));

      const renderTranslationIntoPanel = (tr, modelLabel) => {
        if (panelSubmeta) panelSubmeta.textContent = modelLabel ? `Translated · ${modelLabel}` : 'Bilingual Edition';
        const trRender = renderMarkdown(tr.content || '', { lang: targetLang, dedupeCoverUrl: coverUrl });
        panelScroll.innerHTML = `
          <div class="${targetLang === 'zh' ? 'lang-zh' : 'lang-en'}">
            <h2 class="panel-article-title ${targetLang === 'zh' ? 'lang-zh' : ''}">${escapeHtml(tr.title || '')}</h2>
            ${tr.description ? `<div class="panel-summary">${escapeHtml(tr.description)}</div>` : ''}
            <div class="article-prose ${targetLang === 'zh' ? 'lang-zh' : 'lang-en'}">${trRender.html}</div>
          </div>
        `;
      };

      const cached = translationsMap?.[postId];
      if (cached && cached.target_lang === targetLang && cached.content) {
        renderTranslationIntoPanel(cached, cached.model || 'LLM');
        if (panelFullLink) {
          panelFullLink.href = `./posts/${encodeURIComponent(postId)}/${targetLang}/`;
          panelFullLink.hidden = false;
        }
      } else {
        if (panelSubmeta) panelSubmeta.textContent = 'Awaiting sync · Live translate ready';
        if (panelFullLink) panelFullLink.hidden = true;
        mountByokTranslator(panelScroll, post, sourceLang, targetLang, (tr, model) => {
          renderTranslationIntoPanel(tr, model);
        });
      }
    } catch (err) {
      mainTarget.innerHTML = `<div class="empty-search">Could not load this essay (${escapeHtml(err.message)}). <a href="./index.html">Return to all essays</a>.</div>`;
    }
  }

  /* BOOT ------------------------------------------------------------------- */
  document.addEventListener('DOMContentLoaded', () => {
    const yearEl = document.getElementById('current-year');
    if (yearEl) yearEl.textContent = String(new Date().getFullYear());

    initTheme();
    initFontScale();
    initScrollChrome();
    initBilingualPanel();
    initCopyLinks();
    initBrowseLangToggle();
    initHomePage();
    initDynamicPostPage();
  });
})();
