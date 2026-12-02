CHENGLIN'S THOUGHTS — BILINGUAL PERSONAL BLOG
=============================================
Live site:   https://puachenglin.github.io/chenglinpua-blog/
Repository:  https://github.com/puachenglin/chenglinpua-blog
Database:    Firebase Firestore (project: chenglin-pua-blog, collection: "blog post")

WHAT THIS SITE DOES
- Midnight Navy & Sapphire Teal editorial design with OS-aware Light Mode & Dark Mode + one-click Light / Dark switch (harmonized with your main personal portfolio).
- Collapsible, resizable Bilingual Side Panel on every essay (with Sync Scroll, Alt+T shortcut, and mobile drawer).
- Automatic language detection (English <-> Chinese) + LLM auto-translation cached in data/translations.json.
- Full Google Search optimization behind the scenes: pre-rendered static HTML pages for the homepage, About page (/about/), and both English (/posts/<id>/) and Chinese (/posts/<id>/zh/) editions, plus hreflang tags, JSON-LD schema, and sitemap.xml.

KEY FILES
- tools/sync_blog.py            Syncs Firestore -> translates new/edited essays -> rebuilds all HTML & SEO files.
- assets/blog.css & blog.js     Shared styling and interactive bilingual side panel.
- data/translations.json        Cached EN <-> ZH translations (unchanged posts are never re-translated).
- posts/<id>/                   Pre-rendered static pages (original + translated language sub-folder).
- .github/workflows/sync-firebase-blog.yml   Automatic cloud sync every 6 hours (or one-click in GitHub Actions).
- .env                          LOCAL ONLY (never uploaded to GitHub) — stores your LLM API key for local sync.

HOW TO USE
1. Preview locally:             Double-click preview-site.bat -> opens http://localhost:8000/
2. Sync & translate locally:    Double-click sync-blog.bat
3. Upload to GitHub Pages:      Double-click publish-to-github.bat -> review changes -> type YES
4. Hands-free cloud auto-sync:  See HOW_TO_PUBLISH.txt to add LLM_API_KEY in GitHub Repository Secrets once,
                                then every new English or Chinese essay you add to Firebase auto-translates
                                and publishes to Google Search automatically.
