import type { APIRoute } from "astro";
import { site, boardProjects, projectPath } from "../lib/site";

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
  const seen = new Set<string>();
  const items = [...boardProjects("today"), ...boardProjects("weekly")]
    .filter((project) => {
      if (seen.has(project.full_name)) return false;
      seen.add(project.full_name);
      return true;
    })
    .slice(0, 30);
  const pubDate = new Date(`${site.meta.data_date}T00:00:00Z`).toUTCString();
  const entries = items
    .map((project) => {
      const link = `${base}${projectPath(project)}`;
      return `    <item>
      <title>${escapeXml(project.title_cn)}</title>
      <link>${escapeXml(link)}</link>
      <guid>${escapeXml(link)}</guid>
      <description>${escapeXml(project.summary_cn)}</description>
      <pubDate>${pubDate}</pubDate>
    </item>`;
    })
    .join("\n");
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>${escapeXml(site.meta.site_name)} · 今日热门 / 7 日飙升</title>
    <link>${escapeXml(base)}</link>
    <description>${escapeXml(site.meta.description)}</description>
    <language>zh-cn</language>
    <lastBuildDate>${pubDate}</lastBuildDate>
    <atom:link href="${escapeXml(`${base}/rss.xml`)}" rel="self" type="application/rss+xml" />
${entries}
  </channel>
</rss>`;
  return new Response(xml, { headers: { "Content-Type": "application/rss+xml; charset=utf-8" } });
};
