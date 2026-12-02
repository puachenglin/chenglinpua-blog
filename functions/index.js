const functions = require('firebase-functions');
const admin = require('firebase-admin');

admin.initializeApp();
const db = admin.firestore();
const SITE_URL = 'https://puachenglin.github.io/chenglinpua-blog';
const COLLECTION_NAME = 'blog post';

function escapeHtml(value = '') {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function escapeXml(value = '') {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

function stripMarkdown(value = '') {
  return String(value)
    .replace(/!\[[^\]]*\]\([^)]+\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/[`*_>#~]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function truncate(value = '', length = 180) {
  const text = stripMarkdown(value);
  if (text.length <= length) return text;
  return `${text.substring(0, length).trim()}...`;
}

function getDescription(post) {
  if (post.description && post.description.trim()) return post.description.trim();
  if (post.content && post.content.trim()) return truncate(post.content, 180);
  return "Read this essay on Chenglin's Thoughts.";
}

function resolveImageUrl(post) {
  const keys = Object.keys(post || {});
  for (const cand of ['coverimageurl', 'coverimage', 'coverurl', 'imageurl', 'image', 'thumbnailurl']) {
    const match = keys.find((k) => k.toLowerCase() === cand);
    if (match && typeof post[match] === 'string' && post[match].trim() && !post[match].startsWith('gs://')) {
      return post[match].trim();
    }
  }
  const m = String(post.content || '').match(/!\[[^\]]*\]\((https?:\/\/[^)\s]+)\)/);
  if (m && m[1]) return m[1];
  return `${SITE_URL}/photo/fallback-cover.svg`;
}

function getPublishDate(post) {
  if (post.publishDate && typeof post.publishDate.toDate === 'function') {
    return post.publishDate.toDate();
  }
  return new Date();
}

function getModifiedDate(post, publishDate) {
  if (post.updatedAt && typeof post.updatedAt.toDate === 'function') return post.updatedAt.toDate();
  if (post.modifiedDate && typeof post.modifiedDate.toDate === 'function') return post.modifiedDate.toDate();
  return publishDate;
}

function renderMarkdownLite(content = '') {
  const blocks = String(content).replace(/\r\n/g, '\n').split(/\n{2,}/).map((b) => b.trim()).filter(Boolean);
  if (!blocks.length) return '<p>No article content is available yet.</p>';
  return blocks.map((block) => {
    if (/^###\s+/.test(block)) return `<h3>${escapeHtml(block.replace(/^###\s+/, ''))}</h3>`;
    if (/^##?\s+/.test(block)) return `<h2>${escapeHtml(block.replace(/^##?\s+/, ''))}</h2>`;
    return `<p>${escapeHtml(block).replace(/\n/g, '<br>')}</p>`;
  }).join('\n');
}

function renderPostHtml({ title, description, imageUrl, canonicalUrl, publishIso, modifiedIso, publishReadable, bodyHtml }) {
  const schema = {
    '@context': 'https://schema.org',
    '@type': 'BlogPosting',
    mainEntityOfPage: { '@type': 'WebPage', '@id': canonicalUrl },
    headline: title,
    description,
    image: imageUrl,
    author: { '@type': 'Person', name: 'Chenglin Pua' },
    publisher: { '@type': 'Organization', name: "Chenglin's Thoughts" },
    datePublished: publishIso,
    dateModified: modifiedIso
  };

  return `<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${escapeHtml(title)} | Chenglin's Thoughts</title>
  <meta name="description" content="${escapeHtml(description)}" />
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1" />
  <link rel="canonical" href="${escapeHtml(canonicalUrl)}" />
  <meta property="og:title" content="${escapeHtml(title)}" />
  <meta property="og:description" content="${escapeHtml(description)}" />
  <meta property="og:image" content="${escapeHtml(imageUrl)}" />
  <meta property="og:url" content="${escapeHtml(canonicalUrl)}" />
  <meta property="og:type" content="article" />
  <meta property="article:published_time" content="${escapeHtml(publishIso)}" />
  <meta property="article:modified_time" content="${escapeHtml(modifiedIso)}" />
  <script type="application/ld+json">${JSON.stringify(schema)}</script>
  <link rel="stylesheet" href="${SITE_URL}/assets/blog.css" />
</head>
<body>
  <main class="reader-shell">
    <div class="reader-workspace">
      <article class="primary-pane">
        <p><a href="${SITE_URL}/">&larr; All Essays</a></p>
        <h1 class="article-title">${escapeHtml(title)}</h1>
        <p style="color:var(--ink-muted);margin-bottom:1.5rem;">Published on ${escapeHtml(publishReadable)}</p>
        <div class="article-summary"><p>${escapeHtml(description)}</p></div>
        <div class="article-prose">${bodyHtml}</div>
      </article>
    </div>
  </main>
</body>
</html>`;
}

function getPostIdFromRequest(req) {
  if (req.query && req.query.id) return decodeURIComponent(String(req.query.id));
  const cleanPath = (req.path || req.originalUrl || req.url || '').split('?')[0];
  const parts = cleanPath.split('/').filter(Boolean);
  if (parts[0] === 'posts' && parts[1]) return decodeURIComponent(parts[1]);
  return decodeURIComponent(parts[parts.length - 1] || '');
}

exports.renderPost = functions.https.onRequest(async (req, res) => {
  try {
    const postId = getPostIdFromRequest(req);
    if (!postId) return res.status(404).send("Sorry, we couldn't find that post.");
    const docSnap = await db.collection(COLLECTION_NAME).doc(postId).get();
    if (!docSnap.exists) return res.status(404).send("Sorry, we couldn't find that post.");

    const post = docSnap.data();
    const publishDate = getPublishDate(post);
    const modifiedDate = getModifiedDate(post, publishDate);
    const html = renderPostHtml({
      title: post.title || 'Untitled essay',
      description: getDescription(post),
      imageUrl: resolveImageUrl(post),
      canonicalUrl: `${SITE_URL}/posts/${encodeURIComponent(postId)}/`,
      publishIso: publishDate.toISOString(),
      modifiedIso: modifiedDate.toISOString(),
      publishReadable: publishDate.toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric' }),
      bodyHtml: renderMarkdownLite(post.content || '')
    });

    res.set('Content-Type', 'text/html; charset=UTF-8');
    res.set('Cache-Control', 'public, max-age=300, s-maxage=600');
    res.status(200).send(html);
  } catch (error) {
    console.error('renderPost failed:', error);
    res.status(500).send('An unexpected error occurred while loading the post.');
  }
});

exports.sitemap = functions.https.onRequest(async (req, res) => {
  try {
    const snapshot = await db.collection(COLLECTION_NAME).get();
    const urls = snapshot.docs.map((docSnap) => {
      const post = docSnap.data();
      const publishDate = getPublishDate(post);
      const modifiedDate = getModifiedDate(post, publishDate);
      const lastmod = modifiedDate.toISOString().split('T')[0];
      return `\n  <url>\n    <loc>${escapeXml(`${SITE_URL}/posts/${encodeURIComponent(docSnap.id)}/`)}</loc>\n    <lastmod>${escapeXml(lastmod)}</lastmod>\n    <changefreq>monthly</changefreq>\n    <priority>0.85</priority>\n  </url>`;
    }).join('');

    const xml = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url>\n    <loc>${escapeXml(`${SITE_URL}/`)}</loc>\n    <changefreq>weekly</changefreq>\n    <priority>1.0</priority>\n  </url>${urls}\n</urlset>`;
    res.set('Content-Type', 'application/xml; charset=UTF-8');
    res.set('Cache-Control', 'public, max-age=3600');
    res.status(200).send(xml);
  } catch (error) {
    console.error('sitemap failed:', error);
    res.status(500).send('Failed to generate sitemap');
  }
});
