import { readFileSync } from "node:fs";
import { defineConfig } from "astro/config";

const data = JSON.parse(
  readFileSync(new URL("./src/data/site.json", import.meta.url), "utf8"),
);

export default defineConfig({
  site: data.meta.site_url,
  output: "static",
  trailingSlash: "never",
  build: {
    format: "directory",
  },
});
