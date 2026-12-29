// The donor is forwarded at once, also when both bus servers are down; the server adds the click to the day's total behind it.
import { origin } from "./api/[[path]].js";

const KOFI = "https://ko-fi.com/littlelanternlabs";

export function onRequest({ request, waitUntil }) {
  if (request.method === "GET") waitUntil(origin(request, new URL("/donate", request.url)));
  return new Response(null, { status: 302, headers: { location: KOFI, "cache-control": "no-store", "x-robots-tag": "noindex" } });
}
