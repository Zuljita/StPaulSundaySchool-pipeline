/**
 * The public Sunday School site.
 *
 * WHAT THIS WORKER IS
 *
 * A map from a URL path to an R2 key, and nothing else. It holds no
 * curriculum, renders no text, and makes no decision about what may be
 * published. Every one of those decisions was already made, upstream and
 * on purpose:
 *
 *   tools/build.py         refuses to render a Sunday that is not approved
 *   tools/publish_site.py  re-checks the hash and the approval, then stages
 *   tools/publish_r2.py    uploads what was staged
 *
 * So this file can be deployed at any time without touching a word of
 * doctrine, and a Sunday can be published without deploying. Those two
 * things moving independently is the point of the split.
 *
 * WHY R2 RATHER THAN STATIC ASSETS
 *
 * Static assets ship with the Worker, and the Worker lives in the public
 * pipeline repository while the curriculum lives in the private data
 * repository. Bundling pages into the deploy would mean this repository's
 * CI needed a checkout of the content to deploy the site, which is the
 * separation the whole project rests on. Reading from R2 keeps the
 * machinery publishable and the content private, and lets whoever holds
 * $STPAUL_DATA publish without any access to Cloudflare deploys.
 *
 * THE ONLY SCRIPT IS THE SERVICE WORKER
 *
 * The pages carry no inline script and no event handlers: curriculum
 * text is escaped when it is rendered, and the CSP below allows no
 * inline execution, so even a missed escape cannot run. The single
 * external script registers a service worker, which is what makes the
 * site installable on a phone and readable without signal.
 *
 * That worker is an addition, never a dependency. Every page renders
 * completely with JavaScript switched off.
 *
 * BINDINGS (wrangler.toml)
 *   SITE                   the R2 bucket publish_r2.py uploads to
 */

// The site is served from R2 under keys that are exactly its URL paths.
// A directory resolves to index.html; nothing else is rewritten.
const INDEX = "index.html";

// Nothing inline may run, nothing may frame the page, and script may
// only come from this origin, which is the registration file and the
// service worker it registers. Fonts come from Google, which is where
// design_standards/tokens/fonts.css points; if the church ever licenses
// desktop cuts and self-hosts them, tighten style-src and font-src to
// 'self' at the same time.
//
// 'unsafe-inline' must never appear here. The reason the escaping in
// render/site.py is not the only line of defence is that this header
// refuses to execute anything the page did not load from this origin as
// a file.
const CSP = [
  "default-src 'none'",
  "script-src 'self'",
  "worker-src 'self'",
  "manifest-src 'self'",
  "connect-src 'self'",
  "style-src 'self' https://fonts.googleapis.com",
  "font-src https://fonts.gstatic.com",
  "img-src 'self' data:",
  "media-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'",
].join("; ");

// HTML is short-lived so a republished Sunday reaches readers quickly.
// Everything else revalidates on its ETag, which R2 supplies.
function cacheControl(key) {
  // The service worker decides how long every other object is held on a
  // reader's phone, so it is the one file a stale copy could pin there.
  // Always revalidated.
  if (key === "sw.js") return "no-cache";
  if (key.endsWith(".html")) return "public, max-age=60, stale-while-revalidate=86400";
  if (key.startsWith("handouts/")) return "public, max-age=300";
  // Icons are content-stable and cheap to revalidate on their ETag.
  if (key.startsWith("assets/")) return "public, max-age=3600";
  return "public, max-age=600";
}

function securityHeaders(headers) {
  headers.set("Content-Security-Policy", CSP);
  headers.set("X-Content-Type-Options", "nosniff");
  headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  return headers;
}

/**
 * Turn a request path into an R2 key.
 *
 * Returns null for anything that tries to climb out of the bucket. The
 * check is on the decoded path, because "%2e%2e" is "..".
 */
function keyFor(pathname) {
  let path;
  try {
    path = decodeURIComponent(pathname);
  } catch {
    return null;                       // undecodable percent-escapes
  }

  if (path.includes("\\") || path.includes("\0")) return null;

  const parts = path.split("/").filter((p) => p !== "");
  if (parts.some((p) => p === "." || p === "..")) return null;

  const key = parts.join("/");
  if (key === "") return INDEX;
  // A path with no file extension in its last segment is a directory.
  return /\.[A-Za-z0-9]+$/.test(parts[parts.length - 1]) ? key : `${key}/${INDEX}`;
}

/**
 * Read a Range header against an object of `size` bytes.
 *
 * Returns { offset, length } for one satisfiable range, "unsatisfiable"
 * for one that starts past the end, and null for anything else. Null
 * means send the whole file, which is always a correct answer to a Range.
 */
function byteRange(header, size) {
  const m = /^bytes=(\d*)-(\d*)$/.exec((header || "").trim());
  if (!m || (m[1] === "" && m[2] === "")) return null;

  if (m[1] === "") {                   // the last n bytes
    const length = Math.min(Number(m[2]), size);
    return length > 0 ? { offset: size - length, length } : "unsatisfiable";
  }
  const offset = Number(m[1]);
  const last = m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
  if (m[2] !== "" && Number(m[2]) < offset) return null;
  if (offset >= size) return "unsatisfiable";
  return { offset, length: last - offset + 1 };
}

/**
 * Part of a recording, or null when the whole of it is the answer.
 *
 * Only recordings are served in parts. An iPhone will not play audio from
 * a server that cannot do it, and nobody can skip ahead without it. Every
 * other object is a page or a one-piece handout and is sent whole.
 */
async function partOf(request, bucket, key) {
  if (request.method !== "GET" || !request.headers.has("Range")) return null;

  const head = await bucket.head(key);
  if (head === null) return null;

  // If-Range: a phone holding part of an older recording must be sent the
  // new one whole, never the end of one joined to the start of another.
  const ifRange = request.headers.get("If-Range");
  if (ifRange !== null && ifRange !== head.httpEtag) return null;

  const range = byteRange(request.headers.get("Range"), head.size);
  if (range === null) return null;

  const headers = new Headers();
  head.writeHttpMetadata(headers);
  headers.set("ETag", head.httpEtag);
  headers.set("Cache-Control", cacheControl(key));
  headers.set("Accept-Ranges", "bytes");
  securityHeaders(headers);

  if (range === "unsatisfiable") {
    headers.set("Content-Range", `bytes */${head.size}`);
    return new Response(null, { status: 416, headers });
  }

  const obj = await bucket.get(key, { range });
  if (obj === null) return null;
  // Replaced between the two reads: send the new one whole.
  if (obj.httpEtag !== head.httpEtag) return null;

  const end = range.offset + range.length - 1;
  headers.set("Content-Range", `bytes ${range.offset}-${end}/${head.size}`);
  headers.set("Content-Length", String(range.length));
  return new Response(obj.body, { status: 206, headers });
}

async function notFound(bucket) {
  // The front page doubles as the 404 body: a reader who mistypes a
  // Sunday should land on the list of Sundays, not on a dead end.
  const obj = await bucket.get(INDEX);
  const headers = securityHeaders(new Headers({
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
  }));
  if (!obj) return new Response("Not found\n", { status: 404, headers });
  return new Response(obj.body, { status: 404, headers });
}

export default {
  async fetch(request, env) {
    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response("Method not allowed\n", {
        status: 405,
        headers: securityHeaders(new Headers({ Allow: "GET, HEAD" })),
      });
    }

    const url = new URL(request.url);
    const key = keyFor(url.pathname);
    if (key === null) {
      return new Response("Bad request\n", {
        status: 400,
        headers: securityHeaders(new Headers()),
      });
    }

    const audio = key.endsWith(".m4a");
    if (audio) {
      const part = await partOf(request, env.SITE, key);
      if (part !== null) return part;
    }

    // onlyIf lets R2 answer a conditional request itself, so an unchanged
    // page costs a 304 and no body.
    const obj = await env.SITE.get(key, { onlyIf: request.headers });

    if (obj === null) return notFound(env.SITE);

    const headers = new Headers();
    obj.writeHttpMetadata(headers);
    headers.set("ETag", obj.httpEtag);
    headers.set("Cache-Control", cacheControl(key));
    if (audio) headers.set("Accept-Ranges", "bytes");
    securityHeaders(headers);

    // R2 returns an object with no body when the caller's If-None-Match
    // or If-Modified-Since already matched.
    if (!("body" in obj) || obj.body === null) {
      return new Response(null, { status: 304, headers });
    }

    return new Response(request.method === "HEAD" ? null : obj.body, {
      status: 200,
      headers,
    });
  },
};
