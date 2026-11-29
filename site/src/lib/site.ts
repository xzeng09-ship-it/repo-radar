import raw from "../data/site.json";

export const site = raw as any;
export const projects = Object.values(site.projects) as any[];
export const categories = site.categories as any[];
export const categoryById = new Map(categories.map((category) => [category.id, category]));
export const projectByFull = new Map(projects.map((project) => [project.full_name, project]));

export function project(fullName: string | null | undefined): any | null {
  if (!fullName) return null;
  return projectByFull.get(fullName) || null;
}

export function board(key: string): any {
  return site.boards[key];
}

export function boardProjects(key: string): any[] {
  const value = board(key);
  return (value?.items || []).map((id: string) => project(id)).filter(Boolean);
}

export function categoryProjects(id: string, kind: "top" | "weekly" | "new" = "top"): any[] {
  const category = categoryById.get(id);
  const ids = category?.[`${kind}_ids`] || [];
  return ids.map((fullName: string) => project(fullName)).filter(Boolean);
}

export function categoryName(id: string): string {
  return categoryById.get(id)?.name || "实用工具";
}

export function projectPath(project: any): string {
  return `/r/${project.slug}`;
}

export function formatNumber(value: number | null | undefined): string {
  const number = Number(value || 0);
  if (number >= 10000) {
    return `${(number / 10000).toFixed(1).replace(/\.0$/, "")}万`;
  }
  if (number >= 1000) {
    return `${(number / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  }
  return number.toLocaleString("zh-CN");
}

export function formatGrowth(value: number | null | undefined): string {
  if (value === null || value === undefined) return "数据积累中";
  const number = Number(value);
  return `${number > 0 ? "+" : ""}${formatNumber(number)}`;
}

export function metricLabel(key: string): string {
  return {
    today: "今日增长",
    week: "7 日增长",
    month: "30 日增长",
    stars: "Stars",
    created: "创建时间",
  }[key] || "Stars";
}

export function metricValue(projectValue: any, key: string): string {
  if (key === "created") return (projectValue.created_at || "").slice(0, 10) || "未知";
  if (key === "stars") return formatNumber(projectValue.stars);
  return formatGrowth(projectValue.growth?.[key]);
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "未知";
  return value.slice(0, 10);
}

export function categoryEmoji(id: string): string {
  return categoryById.get(id)?.emoji || "🧰";
}
