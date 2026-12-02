# Chenglin's Thoughts — Future Agent Notes

- **Live site**: `https://puachenglin.github.io/chenglinpua-blog/` (GitHub Pages from `puachenglin/chenglinpua-blog`, branch `main`).
- **Source database**: Firebase Firestore project `chenglin-pua-blog`, collection `blog post` (public read via Firestore REST API).
- **Primary generator**: `tools/sync_blog.py` (Python 3.7+ stdlib only, zero external packages).
  - Fetches all Firestore posts (paginated), handles case-insensitive cover image fields (`coverimageUrl` / `coverImageUrl`) and first embedded markdown image fallback, deduplicates hero cover image from body.
  - Auto-detects language (`en` vs `zh`) and translates new/modified posts (`EN <-> ZH`) via configured LLM API (`openai_compatible` including Alibaba DashScope `qwen3.7-plus`, Paratera `Kimi-K2.6`, DeepSeek, OpenAI; plus `gemini` and `anthropic`).
  - Caches translations in `data/translations.json` keyed by post ID + SHA-256 source hash. Honors manual Firestore translation fields (`title_zh`/`content_zh`, `title_en`/`content_en`) if present.
  - Generates static Google-crawlable HTML: `index.html`, `about/index.html`, `posts/<id>/index.html`, `posts/<id>/<alt-lang>/index.html` (with reciprocal `hreflang`, canonicals, `BlogPosting` + `BreadcrumbList` JSON-LD), plus background SEO files `sitemap.xml`, `llms.txt`, `robots.txt`, and `data/posts-index.json`. Keep visible UI clean and uncluttered (no visible RSS/Sitemap links, no `"Journal"` or `"EN · 中文"` badge clutter — just clean language buttons and the dedicated `About` page).
- **Visual design**: Midnight Navy & Sapphire Teal editorial system in `assets/blog.css` (Light + Obsidian Dark modes auto-matching OS `prefers-color-scheme` with explicit Light/Dark segmented switch) + `assets/blog.js` (collapsible/resizable bilingual side panel, synchronized scroll, mobile slide-over drawer, search, EN/中文 homepage browse toggle, live Firestore check for unsynced new posts, and browser-only BYOK translation fallback on `post.html`).
- **Automation**: `.github/workflows/sync-firebase-blog.yml` runs every 6 hours and on `workflow_dispatch`, using encrypted GitHub Secrets (`LLM_API_KEY`, optional `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_CHINESE_VARIANT`).
- **Security & hygiene**:
  - NEVER commit `.env` or embed real API keys in frontend JS/HTML.
  - Preserve `google88b269c37bd992d0.html` and Google verification meta tag untouched.
  - Keep storage minimal: no `node_modules`, no duplicate images, no random-seed folder names.
  - Local folder is not a Git checkout; use `publish-to-github.bat` to push (it mirrors the site while strictly excluding `.env` and local helper `.bat`/`.ps1` scripts). Never assume local edits are live until pushed, and never promise guaranteed Google indexing.
