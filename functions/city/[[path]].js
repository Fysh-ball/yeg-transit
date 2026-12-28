// The city pages are made by the bus server from the timetable in use, so they come through the same two origins as /api/.
// Search readers get a copy up to an hour old, and one up to a week old when both origins are down.
import { origin } from "../api/[[path]].js";

const FRESH = 3600, KEEP = 7 * 86400;

export async function onRequest({ request, waitUntil }) {
  const url = new URL(request.url);
  url.search = "";
  const hit = request.method === "GET" ? await caches.default.match(url.href) : null;
  if (hit && Date.now() / 1000 - Number(hit.headers.get("x-stored")) < FRESH) return page(hit);
  const r = await origin(request, url);
  if (r.status >= 500) return hit ? page(hit) : new Response("This page is down for a moment. Bus times: https://canadabus.org/", { status: 503, headers: { "cache-control": "no-store", "retry-after": "600" } });
  if (request.method === "GET" && r.status === 200) {
    const copy = new Response(r.clone().body, r);
    copy.headers.set("cache-control", `max-age=${KEEP}`);
    copy.headers.set("x-stored", String(Date.now() / 1000));
    waitUntil(caches.default.put(url.href, copy).catch((e) => console.log("edge cache put", e.message)));
  }
  return page(r);
}

function page(r) {
  const out = new Response(r.body, r);
  out.headers.set("cache-control", "no-cache");
  return out;
}
