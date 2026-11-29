# GitHub雷达

面向普通人的 GitHub 开源工具榜：每天采集、生成 1–2 句中文用途简介，按“我想做什么”分类，输出带独立域名、可被搜索引擎收录的静态网站。

- 站点：Astro 静态站，部署到 Cloudflare Pages
- 数据：Python 脚本 + GitHub Search API
- 摘要与分类：DeepSeek API（OpenAI 兼容接口）；失败时可见回退，但失败率过高会让构建失败
- 每日任务：GitHub Actions，北京时间约 08:00；也支持手动触发
- 站点域名只从 `config/site.yaml` 顶层的 `SITE_URL` 读取

## 目录

```text
config/
  site.yaml          站点地址、SITE_NAME、DEEPSEEK_MODEL、抓取数量、调用上限
  categories.yaml    14 个稳定分类 id、中文名、emoji、说明
  filters.yaml       内容过滤和最低 stars
scripts/
  pipeline.py        GitHub 抓取、快照、摘要、分类、生成站点 JSON
  llm_client.py      DeepSeek 调用、JSON 输出、schema 校验、指数退避、mock/回退
  check_links.py     构建后检查站内链接
data/
  snapshots/         每日快照，保留 90 天明细
  monthly/           90 天前的月度汇总
  summaries.json     AI 摘要缓存（生产运行时生成）
  fixtures/          小规模离线验证数据
site/                Astro 静态站点
.github/workflows/daily.yml
Makefile
requirements.txt
.env.example
```

旧版 `radar.py`、`reports/`、`data/radar.db` 保留作历史参考，新站不依赖它们。

## 本地跑起来

先安装依赖：

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
cd site && npm ci && cd ..
```

### 小规模验证（不需要任何 API key）

```bash
make small
```

它会用 `data/fixtures/sample.json` 的 20 个项目、mock 摘要跑完整数据流水线，构建静态站，再检查内部链接。

也可以手动执行：

```bash
python scripts/pipeline.py --limit 20 --mock --fixture data/fixtures/sample.json
cd site
npm run build
cd ..
python scripts/check_links.py site/dist
```

### 本地预览

```bash
cd site
npm run preview
```

或者：

```bash
python -m http.server 4321 -d site/dist
```

打开 `http://localhost:4321`。

### 全量本地运行

复制 `.env.example` 为 `.env`，填入：

```text
GITHUB_TOKEN=ghp_xxx
DEEPSEEK_API_KEY=sk-xxx
```

然后：

```bash
make daily
```

`make daily` 会处理最多 500 个候选项目、生成真实摘要、构建站点并检查链接。生产构建必须有 `DEEPSEEK_API_KEY`；LLM 失败率超过 20% 时构建会报错，保留上一版线上内容。

## 站点页面

```text
/                 首页
/today            今日新增（最近 24h 创建，稀疏时放宽到 48h）
/weekly           7 日飙升
/monthly          30 日趋势
/stars            总榜 Top 100（每页 20 个）
/stars/2          总榜第 2 页
/new              新项目
/categories       分类入口
/c/<分类id>       分类榜：总榜 Top 50、本周飙升 Top 10、本周新晋
/r/<owner>--<repo> 项目详情
/search           前端静态搜索
/about            数据来源、算法和 AI 说明
/rss.xml          今日新增 + 7 日飙升 RSS
/sitemap.xml
/robots.txt
/404.html
```

所有页面都有独立 `title`、description、canonical、OG；canonical、sitemap、RSS 都使用 `SITE_URL`。

## 修改分类和数量

分类在 `config/categories.yaml`：

- `id` 上线后不要改，URL 依赖它；
- `name`、`emoji`、`description` 可以改；
- 新增分类后，同时把关键词补到 `scripts/llm_client.py` 的 `CATEGORY_RULES`，这样没有 API key 的 mock/回退也能分到新类。

主要配置在 `config/site.yaml`：

- `SITE_NAME`：全站品牌名（header、title、OG、RSS、about 一处生效）；
- `DEEPSEEK_MODEL`：默认 `deepseek-flash`；
- `MAX_LLM_CALLS_PER_DAY`：每日 LLM 调用硬上限，默认 80；
- `data.max_candidates`：本次候选池上限，默认 500；
- `data.max_summaries`：本次最多送入 LLM 的项目数，默认 500；
- `data.today_window_hours` / `today_fallback_hours`：今日新增窗口 24h，稀疏时放宽到 48h；
- `data.today_min_stars` / `today_min_count`：今日新增最低 stars 5，最低展示数 10；
- `data.category_top` / `weekly_top` / `new_top`：分类页数量；
- `llm.batch_size` / `max_retries` / `failure_threshold`：批大小、退避重试、失败率阈值；
- `data.readme_concurrency`：并发读取 README 的线程数，默认 8。

过滤规则在 `config/filters.yaml`，支持关键词、topics、owner 和最低 stars。

## GitHub Actions + Cloudflare Pages 部署

### 1. 创建 GitHub 仓库

如果还没有仓库，把本目录推到 GitHub。仓库里不要提交 `.env`。

### 2. 创建 Cloudflare Pages 项目

1. 打开 Cloudflare Dashboard → **Workers & Pages**。
2. **Create** → **Pages** → **Direct Upload**。
3. 项目名填 `repo-radar`（或你喜欢的名字）。
4. 不需要连接 Git；GitHub Actions 会部署。

工作流里的项目名在 `.github/workflows/daily.yml` 的 `CLOUDFLARE_PROJECT_NAME`；如果这里改了名字，两处一起改。

### 3. 获取 Cloudflare Account ID

Cloudflare Dashboard → **Workers & Pages** → 右侧 **Account ID**，复制。

### 4. 创建 Cloudflare API Token

1. Cloudflare 右上角头像 → **My Profile** → **API Tokens**。
2. **Create Token** → **Create Custom Token**。
3. 权限至少包含：
   - **Account** → **Cloudflare Pages** → **Edit**
   - 如果保存时提示，再补 **Account** → **Account Settings** → **Read**
4. 创建后复制 token（只显示一次）。

### 5. 添加 GitHub Secrets

GitHub 仓库 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**：

| Secret | 从哪里来 |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | 上一步创建的 token |
| `CLOUDFLARE_ACCOUNT_ID` | Cloudflare 右侧 Account ID |
| `DEEPSEEK_API_KEY` | https://platform.deepseek.com → API Keys → Create API Key |

DeepSeek key 的获取路径：登录 DeepSeek 开放平台 → **API Keys** → **Create API Key** → 复制 `sk-...`。它只显示一次；不要发到聊天或提交到仓库。

`GITHUB_TOKEN` 不需要手动创建：GitHub Actions 每次运行会提供临时 token；工作流里用 `secrets.GITHUB_TOKEN` 调用 GitHub API。不要把自己的长期 token 提交进仓库。

### 6. 首次运行

GitHub 仓库 → **Actions** → **Daily GitHub Radar** → **Run workflow**。

- 采集 → DeepSeek 摘要/分类 → 生成站点 → 构建 → 检查链接 → Cloudflare Pages 部署。
- 先用 `limit=20` 做冒烟测试，再跑默认 `500`。
- 部署成功后会得到类似 `https://repo-radar-3vj.pages.dev` 的默认域名；如果项目名没有冲突，也可能没有后缀。
- 每天北京时间约 08:00 自动运行（cron 是 `0 0 * * *` UTC）；GitHub 可能延迟几分钟到几十分钟。
- LLM 失败率超过 20% 时，工作流报错、自动开 Issue，并保留上一次成功版本。
- DeepSeek 调用次数和 token 用量会写在 Actions 日志里。

如果第一次构建时提示 Pages 项目不存在，回到第 2 步确认项目名与 `CLOUDFLARE_PROJECT_NAME` 一致。

## 3 分钟绑域名指南

### 买域名

推荐在 **Cloudflare Registrar** 买 `.com`、`.net`、`.top` 等。不要用 `.cn`，避免备案流程。

如果域名已在别处购买：在 Cloudflare 添加站点，按提示把 nameserver 改到 Cloudflare。

### 绑定根域名

1. 打开 Cloudflare → **Workers & Pages** → 你的 Pages 项目。
2. **Custom domains** → **Set up a custom domain**。
3. 输入根域名，例如 `example.com`，按提示添加 DNS 记录。
4. 等证书自动签发（通常几分钟）。

### 绑定 www 并 301 到根域名

1. 在 Pages → **Custom domains** 再添加 `www.example.com`。
2. 打开 **Rules** → **Redirect Rules** → **Create rule**。
3. 条件：**Hostname** equals `www.example.com`。
4. 目标：`https://example.com`（保留原路径；可写 `concat("https://example.com", http.request.uri.path)`）。
5. 状态码：**301**，保留查询字符串。

这样访问 `www.example.com/anything` 会跳到 `example.com/anything`。

### 更新站点域名

只改一个地方：

```yaml
# config/site.yaml
SITE_URL: "https://example.com"
```

然后重新运行 GitHub Actions（或在本地跑 `make daily` 后推送）。canonical、sitemap、RSS 和 OG 都会跟着变。

## 搜索引擎收录

### Google Search Console

1. 打开 Google Search Console → 添加资源 → **域名**。
2. 按提示添加 DNS TXT 记录验证。
3. 提交 `https://你的域名/sitemap.xml`。

### 百度站长平台

1. 打开百度搜索资源平台 → 添加站点。
2. 用 DNS 或 HTML 文件验证。
3. 提交 `https://你的域名/sitemap.xml`。

如果使用 `.cn` 域名，需要先完成 ICP 备案。

## 数据、成本和失败保护

- 候选池用多个 stars 区间查询 + 近 30 天新项目查询，避免单次搜索 1,000 条上限。
- 每日快照写入 `data/snapshots/YYYY-MM-DD.json`；保留 90 天，更早的按月汇总到 `data/monthly/`。
- 摘要缓存写入 `data/summaries.json`，key 是 `owner/repo`；description 或 README 内容 hash 变化才重新调用。
- 没有历史快照时，增长显示“数据积累中”，并先用总 stars 作为冷启动参考；不会假装 0 增长。
- 工作流会记录 LLM 调用次数、输入/输出 token 和预估美元成本；`llm.max_calls` 是硬上限。
- 每日任务失败时不部署新版本，网站继续显示上一次成功版本；并自动创建 Issue。
- 单个 GitHub 查询、README 获取或 LLM 批次失败会降级处理，不会让整个构建崩掉。

## AI 内容边界

AI 只读取仓库的 description、topics 和 README 摘录，不允许编造 README 里没有的功能。信息不足时会写保守表述，并在卡片和详情页标记“简介信息有限”。分类是启发式 + AI 判断，不是官方分类；点进详情页看 GitHub 原文最可靠。

## 常见问题

**本地没有 key 能跑吗？**  
可以。`make small` 使用 fixture + mock，不联网、不调用 DeepSeek。生产构建没有 key 时会直接失败（保留上一版网站），这样不会把模板内容当成 AI 结果发布。

**为什么本周榜是“数据积累中”？**  
新站第一天没有历史快照，约连续采集 7 天后 7 日榜才完整；30 日榜需要约 30 天。

**为什么网站还是默认 pages.dev？**  
先把 Pages 项目部署成功，再加自定义域名；然后改 `config/site.yaml` 顶层的 `SITE_URL` 并重新部署。

**Cloudflare 部署失败怎么办？**  
先看 Actions 日志和自动创建的 Issue；重点检查 `CLOUDFLARE_API_TOKEN` 权限、`CLOUDFLARE_ACCOUNT_ID` 和 Pages 项目名。失败不会把现有网站变成空白。

**如何只跑 20 个项目？**  
在 Actions 手动运行 `Daily GitHub Radar` 时把 `limit` 填 `20`；本地用 `--limit 20`。
