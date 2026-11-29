import type { APIRoute } from "astro";
import { site, categories, projects } from "../lib/site";

const escapeXml = (value: unknown) =>
  String(value ?? "").replace(/[<>&'"]/g, (character) => ({
    "<": "&lt;",
    ">": "&gt;",
    "&": "&amp;",
    "'": "&apos;",
    '"': "&quot;",
  }[character] || character));

export const GET: APIRoute = () => {
  const base = String(site.meta.site_url).replace(/\/$/, "");
  const paths = [
    "/",
    "/today",
    "/weekly",
    "/monthly",
    "/stars",
    ...Array.from(
      { length: Math.max(0, Math.ceil(site.boards.stars.items.length / 20) - 1) },
      (_, index) => `/stars/${index + 2}`,
    ),
    "/new",
    "/categories",
    "/search",
    "/about",
    ...categories.map((category) => `/c/${category.id}`),
    ...projects.map((project) => `/r/${project.slug}`),
  ];
  const lastmod = site.meta.data_date;
  const urls = paths
    .map(
      (path) => `  <url><loc>${escapeXml(`${base}${path}`)}</loc><lastmod>${lastmod}</lastmod></url>`,
    )
    .join("\n");
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${urls}
</urlset>`;
  return new Response(xml, { headers: { "Content-Type": "application/xml; charset=utf-8" } });
};
