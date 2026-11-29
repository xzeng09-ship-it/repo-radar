import type { APIRoute } from "astro";
import { site } from "../lib/site";

export const GET: APIRoute = () => {
  const base = String(site.meta.site_url).replace(/\/$/, "");
  return new Response(`User-agent: *\nAllow: /\nSitemap: ${base}/sitemap.xml\n`, {
    headers: { "Content-Type": "text/plain; charset=utf-8" },
  });
};
