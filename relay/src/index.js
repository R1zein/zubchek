// Keep the legacy /v1 route while dental OpenAI clients use /openai/v1.

// Headers that would leak the caller's origin or confuse the upstream.
const DROP_HEADERS = ["host", "cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded"];

export default {
  async fetch(request, env) {
    const prefix = env.RELAY_PREFIX ? `/${env.RELAY_PREFIX}` : null;
    const url = new URL(request.url);

    // Unknown path or relay not configured: look like nothing is here.
    if (!prefix || !url.pathname.startsWith(`${prefix}/`)) {
      return new Response("Not found", { status: 404 });
    }

    const path = url.pathname.slice(prefix.length);
    const openai = path.startsWith("/openai/v1/");
    if (!openai && !path.startsWith("/v1/")) {
      return new Response("Not found", { status: 404 });
    }
    const target = new URL(openai ? "https://api.openai.com" : "https://api.anthropic.com");
    target.pathname = openai ? path.slice("/openai".length) : path;
    target.search = url.search;
    const headers = new Headers(request.headers);
    for (const h of DROP_HEADERS) headers.delete(h);

    return fetch(target, {
      method: request.method,
      headers,
      body: ["GET", "HEAD"].includes(request.method) ? undefined : request.body,
      redirect: "manual",
    });
  },
};
