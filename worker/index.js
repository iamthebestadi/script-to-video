// Online version: login, saved projects and videos. Everything else goes to the container that makes the videos.
import { Container, ContainerProxy, getContainer } from "@cloudflare/containers";
export { ContainerProxy };

const FILE = /^(media|output)\/[0-9a-f]{32}\.[a-z0-9]{2,4}$/;
const MEDIA_ID = /[0-9a-f]{32}\.[a-z0-9]{2,4}/g;
const ID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const TYPES = { mp4: "video/mp4", srt: "application/x-subrip; charset=utf-8", txt: "text/plain; charset=utf-8" };
const json = (data, status = 200) => Response.json(data, { status, headers: { "Cache-Control": "no-store" } });
const fail = (detail, status) => json({ detail }, status);

export class Studio extends Container {
  defaultPort = 8000;
  sleepAfter = "10m";
  constructor(ctx, env) {
    super(ctx, env);
    this.envVars = { STORE_URL: "http://files.internal" };
    for (const k of ["GEMINI_API_KEY", "PEXELS_API_KEY"]) if (env[k]) this.envVars[k] = env[k];
  }
  // A video that is still being made must finish even when the browser is closed.
  async onActivityExpired() {
    let busy = false;
    try {
      busy = (await (await this.containerFetch("http://studio/api/busy")).json()).busy;
    } catch {}
    if (busy) this.renewActivityTimeout();
    else await this.stop();
  }
}

// What the container may reach here: its own files, and the list of finished videos (as the signed-in user).
Studio.outboundByHost = {
  "files.internal": async (request, env) => {
    const key = new URL(request.url).pathname.slice(1);
    if (key === "videos" && request.method === "POST")
      return db(env, request.headers.get("x-user-token"), "videos", { method: "POST", body: await request.text() });
    if (!FILE.test(key)) return new Response(null, { status: 400 });
    if (request.method === "PUT") {
      await env.FILES.put(key, request.body);
      return new Response(null, { status: 204 });
    }
    const file = await env.FILES.get(key);
    return new Response(file?.body ?? null, { status: file ? 200 : 404 });
  },
};

function db(env, token, path, init = {}) {
  return fetch(`${env.SUPABASE_URL}/rest/v1/${path}`, {
    ...init,
    headers: { apikey: env.SUPABASE_PUBLISHABLE_KEY, Authorization: `Bearer ${token}`, "Content-Type": "application/json", ...init.headers },
  });
}

function auth(env, path, init = {}) {
  return fetch(`${env.SUPABASE_URL}/auth/v1/${path}`, {
    ...init, headers: { apikey: env.SUPABASE_PUBLISHABLE_KEY, "Content-Type": "application/json", ...init.headers },
  });
}

const cookie = (name, value, url, age) =>
  `${name}=${value}; Path=/; HttpOnly; SameSite=Strict; Max-Age=${age}${url.protocol === "https:" ? "; Secure" : ""}`;
const sessionCookies = (s, url) => [cookie("access", s.access_token, url, s.expires_in), cookie("refresh", s.refresh_token, url, 2592000)];
const allowed = (user, env) => !!env.ALLOWED_EMAIL && user?.email?.toLowerCase() === env.ALLOWED_EMAIL.toLowerCase();

const known = new Map();      // checked tokens, for a minute, so that polling does not ask Supabase every time
const refreshing = new Map(); // several requests may need a new token at once, but it can be exchanged only once

async function isValid(token, env) {
  if ((known.get(token) ?? 0) > Date.now()) return true;
  const r = await auth(env, "user", { headers: { Authorization: `Bearer ${token}` } });
  if (!r.ok || !allowed(await r.json(), env)) return false;
  if (known.size > 100) known.clear();
  known.set(token, Date.now() + 60000);
  return true;
}

function secondsLeft(token) {
  try {
    return JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).exp - Date.now() / 1000;
  } catch {
    return 0;
  }
}

/** The signed-in user's token, renewed early so that it outlives a long render. */
async function session(request, env, url) {
  const jar = Object.fromEntries((request.headers.get("Cookie") ?? "").split(/;\s*/).map((c) => c.split(/=(.*)/s).slice(0, 2)));
  const left = jar.access ? secondsLeft(jar.access) : 0;
  if (left > 1800 && (await isValid(jar.access, env))) return { token: jar.access, cookies: [] };
  if (jar.refresh) {
    if (!refreshing.has(jar.refresh)) {
      const work = auth(env, "token?grant_type=refresh_token", { method: "POST", body: JSON.stringify({ refresh_token: jar.refresh }) })
        .then((r) => (r.ok ? r.json() : null));
      refreshing.set(jar.refresh, work);
      work.catch(() => null).then(() => setTimeout(() => refreshing.delete(jar.refresh), 5000));
    }
    const s = await refreshing.get(jar.refresh);
    if (s && allowed(s.user, env)) return { token: s.access_token, cookies: sessionCookies(s, url) };
  }
  if (left > 30 && (await isValid(jar.access, env))) return { token: jar.access, cookies: [] };
  return null;
}

async function login(request, env, url) {
  const { email, password } = await request.json().catch(() => ({}));
  if (typeof email !== "string" || typeof password !== "string") return fail("Enter your email and password.", 400);
  const r = await auth(env, "token?grant_type=password", { method: "POST", body: JSON.stringify({ email, password }) });
  if (r.status === 429) return fail("Too many attempts. Wait a few minutes and try again.", 429);
  if (r.status >= 500) return fail("The login service is not responding. Try again shortly.", 502);
  const s = await r.json();
  if (!r.ok || !allowed(s.user, env)) return fail("Wrong email or password.", 401);
  const out = json({ email: s.user.email });
  sessionCookies(s, url).forEach((c) => out.headers.append("Set-Cookie", c));
  return out;
}

async function rows(response) {
  if (response.ok) return response.status === 204 ? [] : response.json();
  console.error("database", response.status, await response.text());
  throw new Error("database");
}

async function projects(request, env, token, id) {
  const RETURN = { Prefer: "return=representation" };
  if (!id && request.method === "GET") return json(await rows(await db(env, token, "projects?select=id,name,updated_at&order=updated_at.desc&limit=200")));
  if (request.method === "GET") {
    const [row] = await rows(await db(env, token, `projects?id=eq.${id}&select=id,name,data`));
    return row ? json(row) : fail("That project no longer exists.", 404);
  }
  if (request.method === "DELETE" && id) {
    const [row] = await rows(await db(env, token, `projects?id=eq.${id}`, { method: "DELETE", headers: RETURN }));
    if (!row) return fail("That project no longer exists.", 404);
    const keys = [...new Set(JSON.stringify(row.data).match(MEDIA_ID) ?? [])].map((m) => "media/" + m);
    if (keys.length) await env.FILES.delete(keys.slice(0, 1000));
    return json({ ok: true });
  }
  if (request.method !== "POST" && request.method !== "PATCH") return fail("Not allowed.", 405);
  const body = await request.json().catch(() => ({}));
  const name = String(body.name ?? "").trim().slice(0, 120) || "Untitled";
  if (!body.data || typeof body.data !== "object" || Array.isArray(body.data)) return fail("There is nothing to save.", 400);
  const [row] = await rows(await db(env, token, id ? `projects?id=eq.${id}&select=id` : "projects?select=id", {
    method: id ? "PATCH" : "POST", headers: RETURN, body: JSON.stringify({ name, data: body.data }),
  }));
  return row ? json(row) : fail("That project no longer exists.", 404);
}

async function videos(request, env, token, id) {
  if (!id && request.method === "GET") return json(await rows(await db(env, token, "videos?select=id,title,format,seconds,bytes,created_at&order=created_at.desc&limit=200")));
  if (id && request.method === "DELETE") {
    const [row] = await rows(await db(env, token, `videos?id=eq.${id}&select=id`, { method: "DELETE", headers: { Prefer: "return=representation" } }));
    if (!row) return fail("That video no longer exists.", 404);
    await env.FILES.delete(["mp4", "srt", "txt"].map((k) => `output/${id.replaceAll("-", "")}.${k}`));
    return json({ ok: true });
  }
  return fail("Not allowed.", 405);
}

async function file(request, env, id, kind, download) {
  const obj = await env.FILES.get(`output/${id}.${kind}`, { range: request.headers });
  if (!obj) return fail("That file no longer exists.", 404);
  const headers = new Headers({ "Content-Type": TYPES[kind], "Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600", ETag: obj.httpEtag });
  if (download) headers.set("Content-Disposition", `attachment; filename="video.${kind}"`);
  if (!request.headers.has("Range") || !obj.range) return new Response(obj.body, { headers });
  const start = obj.range.offset ?? obj.size - (obj.range.suffix ?? obj.size), length = obj.range.length ?? obj.size - start;
  headers.set("Content-Range", `bytes ${start}-${start + length - 1}/${obj.size}`);
  return new Response(obj.body, { status: 206, headers });
}

async function api(request, env, url, token) {
  const path = url.pathname;
  let m;
  if (path === "/api/me") return json({ ok: true });
  if ((m = path.match(new RegExp(`^/api/projects(?:/(${ID}))?$`)))) return projects(request, env, token, m[1]);
  if ((m = path.match(new RegExp(`^/api/videos(?:/(${ID}))?$`)))) return videos(request, env, token, m[1]);
  if (request.method === "GET" && (m = path.match(/^\/api\/jobs\/([0-9a-f]{32})\/file\/(mp4|srt|txt)$/)))
    return file(request, env, m[1], m[2], url.searchParams.get("download") === "true");
  const onward = new Request(request);
  onward.headers.delete("Cookie");
  onward.headers.set("x-user-token", token);
  return getContainer(env.STUDIO).fetch(onward);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/api/")) return env.ASSETS.fetch(request);
    try {
      const origin = request.headers.get("Origin");
      if (request.method !== "GET" && origin && origin !== url.origin) return fail("Not allowed.", 403);
      if (url.pathname === "/api/login" && request.method === "POST") return await login(request, env, url);
      const who = await session(request, env, url);
      if (url.pathname === "/api/logout" && request.method === "POST") {
        if (who) {
          await auth(env, "logout?scope=local", { method: "POST", headers: { Authorization: `Bearer ${who.token}` } });
          known.delete(who.token);
        }
        const out = json({ ok: true });
        ["access", "refresh"].forEach((n) => out.headers.append("Set-Cookie", cookie(n, "", url, 0)));
        return out;
      }
      if (!who) return fail("Please sign in.", 401);
      const answer = await api(request, env, url, who.token);
      if (!who.cookies.length) return answer;
      const out = new Response(answer.body, answer);
      who.cookies.forEach((c) => out.headers.append("Set-Cookie", c));
      return out;
    } catch (e) {
      console.error(e);
      return fail("Something went wrong on the server. Please try again.", 502);
    }
  },
};
