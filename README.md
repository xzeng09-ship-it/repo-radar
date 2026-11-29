# GitHub 雷达（repo-radar）

把 GitHub 当成一个每天更新的项目池：自动采集、记录 stars 快照、计算星速，筛出**全站总星 Top 20、今日新增、高星作者新项目、星速、潜力股和 AI Agent / Skills / MCP**，最后生成一个可以直接打开的**静态网页**，以及可复制的 Markdown 分享帖。

只读访问 GitHub 公共 API，不需要账号密码，也不会自动发帖。

## 它能做什么

- 25 条 GitHub Search 查询：
  - 全站总星榜（`stars>=10000` 按 stars 排序取前 20）
  - 最近 1–2 天创建的新项目
  - 最近 7 天 / 30 天的新项目
  - `ai-agents`、`claude`、`claude-code`、`claude-skills`、`agent-skills`
  - `mcp`、`mcp-server`、`llm`、`rag`
  - `developer-tools`、`self-hosted`、`automation`
  - `chatgpt`、`video`、`trading`
- 每次运行写入 SQLite 快照，记录 stars / forks / open issues。
- **高星作者标注**：对今日新增项目的发布者做历史抽样；如果发布者此前的项目 ≥ 10,000 stars，页面和分享帖会显示 👑 徽章，并给出此前最高项目。
- 星速三种口径自动选择：
  1. 有 `GITHUB_TOKEN`：用 stargazers 时间戳精确回填近 7 天星速。
  2. 有两天以上快照：用快照净增 stars / 天数。
  3. 首次运行：用 GitHub 近期事件里的 star 事件采样估算（带 `*`）。
- 输出 7 个榜单 + 分享帖 + JSON + 单文件 HTML 网页。
- 可选调用本地 Claude CLI 生成中文一句话，并缓存结果。

## 快速开始

要求 Python 3.10+，只用标准库，不需要 `pip install`。

```bat
cd C:\Users\0\repo-radar
python radar.py run
```

第一次无 token 运行约 **5–10 分钟**（搜索 10 次/分钟 + 作者历史抽样 + 事件采样，遇到配额会自动等待）。有 token 会快很多。

只看已有数据、不重新采集：

```bat
python radar.py report
```

只补抓总星榜和今日新增，速度快很多：

```bat
python radar.py collect --only top-stars,new-24h
python radar.py report
```

看数据库状态：

```bat
python radar.py status
```

## 输出文件

| 文件 | 用途 |
| --- | --- |
| `reports/latest.html` | **每日网页**，总星 Top 20 + 今日新增 + 高星作者 + 星速/潜力/AI |
| `reports/YYYY-MM-DD.html` | 当天网页的存档 |
| `reports/YYYY-MM-DD.md` | 完整 Markdown 报告，7 个榜单 + 指标说明 |
| `reports/YYYY-MM-DD-share.md` | 分享帖，直接复制后改语气即可 |
| `reports/latest.md` / `latest-share.md` | 最新一期副本 |
| `reports/YYYY-MM-DD.json` | 结构化数据，方便二次加工 |
| `data/radar.db` | 仓库、快照、星速、作者历史、摘要缓存 |

当前分享帖开头示例：

```text
最近 GitHub 上值得关注的 10 个项目，按今日新增、星速和潜力整理：

1. boykopovar/AnyBox — Compatibility layer for Xbox Series apps on Windows
   https://github.com/boykopovar/AnyBox
   ⭐ 209 · 发布者 @boykopovar · 自创建日均 +209/天 · 其他
   👑 高星作者 · 此前最高：https://github.com/boykopovar/AnyPS5（61,216 stars）
```

## 网页长什么样

`reports/latest.html` 是一个自包含的静态页面，不依赖外部字体、图片或 JS 库：

- **总星 Top 20**：按当前 stars 排序，显示项目中文简介、发布者、组织/用户、语言、创建时间、forks；条形长度相对第 1 名。
- **今日新增**：卡片式展示最近 2 个自然日创建的项目；高星作者项目置顶并带 👑 徽章，卡内写明“发布者此前最高项目 + stars”。
- **更多雷达**：星速、新项目、潜力股、AI 专题四个标签页。
- 深浅色主题切换、复制分享文案按钮、移动端适配。
- 所有数据在生成时写入 HTML，不发起任何外部请求。

## 推荐：接入 GITHUB_TOKEN

### “没有 token”是什么意思？

没有 token = 工具以**匿名方式**调用 GitHub 公共 API。不是不能访问，而是：

- 搜索接口限制 **10 次/分钟**；
- 核心接口限制 **60 次/小时**；
- 无法使用 stargazers 时间戳接口，所以精确星速拿不到；
- 作者历史 API 查询默认最多 10 位（本地已采集到的作者仍会匹配）。

设置 token = 用你的 GitHub 账号身份调用（仍然只读公共数据）：

- 搜索提高到 **30 次/分钟**；
- 核心接口提高到 **5,000 次/小时**；
- 可以用 stargazers 时间戳精确计算近 7 天星速；
- 作者历史抽样最多查询 24 位；
- 匿名配额按 IP 共享，设置 token 后更稳定。

### 创建 token

1. 打开 GitHub → Settings → Developer settings → Personal access tokens。
2. 用 classic token：不需要勾选任何 scope（只读公共数据）。
3. 或用 fine-grained token：选择 Public repositories (read-only)。
4. 生成后复制 `ghp_...` 或 `github_pat_...`。

### 设置 token

任选一种：

```powershell
# 当前 PowerShell 会话
$env:GITHUB_TOKEN = "ghp_xxx"

# 持久化，之后重开终端
setx GITHUB_TOKEN "ghp_xxx"
```

或者在本目录新建 `.env`（已被 `.gitignore` 忽略）：

```text
GITHUB_TOKEN=ghp_xxx
```

不要把 token 发到聊天、截图或提交到仓库里。

设置后重新运行 `python radar.py run`，网页头部的状态会变成“已设置 GITHUB_TOKEN”，星速优先走精确时间戳。

## 每天自动更新

### 方式一：Windows 任务计划程序（本机）

项目里已经放了 `run_daily.bat`，它会：

- 切换到脚本目录
- 运行 `python radar.py run`
- 把日志追加到 `logs\radar.log`

手动创建每天 09:00 的任务（在 cmd 里执行一次）：

```bat
schtasks /Create /SC DAILY /ST 09:00 /TN "GitHub Radar" /TR "C:\Users\0\repo-radar\run_daily.bat" /F
```

立即测试一次：

```bat
schtasks /Run /TN "GitHub Radar"
```

查看/删除：

```bat
schtasks /Query /TN "GitHub Radar" /V /FO LIST
schtasks /Delete /TN "GitHub Radar" /F
```

注意：电脑需要开机；任务计划程序里建议勾选“如果错过计划开始时间，尽快运行”。想同时生成中文摘要，把 `run_daily.bat` 里的运行行改成 `%PY% radar.py run --enrich >> logs\radar.log 2>&1`。

### 方式二：GitHub Actions（云端，不用开电脑）

把模板复制到工作流目录：

```bat
mkdir .github\workflows
copy templates\github-actions-daily.yml .github\workflows\daily.yml
```

然后提交并推送到 GitHub。工作流会：

- 每天 01:00 UTC（北京时间 09:00）运行
- 使用仓库自带的 `GITHUB_TOKEN`
- 提交 `reports/` 和 `data/radar.db`，保留快照历史

如果目标分支有保护规则，自动 push 可能失败，需要放宽规则或改成只上传 artifact。Actions 里不跑中文摘要（没有本地 Claude 登录态），需要中文就在本机跑 `--enrich`。

## 七个榜单怎么看

| 榜单 | 排序依据 | 适合用来找什么 |
| --- | --- | --- |
| ⭐ 总星 Top 20 | 全 GitHub 当前 stars，排除 fork/归档 | 全站最知名的项目，回答“现在最火的是什么” |
| 🆕 今日新增 | 最近 2 个自然日创建，按高星作者优先 + stars | 今天刚出现的新项目，尤其高星作者的新作 |
| 🔥 星速榜 | 近期日均净增 stars | 最近正在起量的项目 |
| 🚀 新项目榜 | 创建 ≤30 天，stars / 年龄 | 最近一个月冒出来的项目 |
| 💎 潜力股 | 100–3,000 stars，近期有更新，星速 + 创建期增速混合 | 还没破圈的小项目 |
| 🤖 AI Agent / Skills / MCP | topics 与描述识别，前几榜不重复 | Agent、技能、MCP、LLM 工具 |
| 🏆 高热度活跃榜 | 3,000+ stars，近期有更新，按总 stars | 已经跑出来但你可能没听过的项目 |

几个口径：

- **星速**：净增 stars / 天数。`*` 表示 GitHub 事件采样估算，不是完整 star 历史。
- **自创建日均**：stars / 仓库年龄天数。新项目和今日新增的主要排序依据。
- **高星作者**：发布者此前最高项目 ≥ 10,000 stars；此前项目需创建于至少 2 天前。作者历史来自本地数据库匹配 + GitHub 搜索抽样，不是完整审计。
- **互动比**：forks / stars。`⚠️` 表示 stars 高但 fork 少，建议点进仓库核实。
- 榜单是发现入口，不是质量背书。star 可以刷，代码、提交、issue 和 fork 更值得看。

## 配置

配置文件是 `config.json`，会与内置默认配置深合并，所以可以只写想改的字段。

常改的几项：

```json
{
  "new_30d_min_stars": 30,
  "topic_min_stars": 50,
  "share_count": 12,
  "topics": ["ai-agents", "mcp", "claude", "rust", "quantitative-finance"],
  "keywords": ["mcp server in:name,description", "llm agent in:name,description"],
  "top_stars_count": 20,
  "daily_new_min_stars": 10,
  "daily_new_show": 18,
  "author_highlight_stars": 10000,
  "author_lookup_limit_unauth": 10,
  "post_intro": "最近 GitHub 上值得关注的 {count} 个项目：",
  "post_outro": "链接都在上面，先收藏再慢慢试。",
  "ignore": ["some-owner/noisy-repo"],
  "ignore_owners": ["spam-org"]
}
```

- 增加 `topics` / `keywords` 会增加查询条数和运行时间，但也能覆盖更多类别。
- `top_stars_count` 控制总星榜条数；`daily_new_limit` 控制今日新增入榜上限。
- `daily_new_show` 控制网页今日新增展示多少张卡片；JSON 里保留完整入榜数据。
- `author_highlight_stars` 控制 👑 门槛；`author_lookup_limit_unauth` 控制无 token 时最多查几位作者。
- `ignore` 填完整仓库名；`ignore_owners` 填 owner 名。
- `share_count` 控制分享帖条数；`report_top` 控制每个次级榜单条数。
- `sleep_unauth` / `sleep_auth` 控制请求间隔；一般不用改。
- `events_sample` 控制无 token 时采样多少个仓库；默认 20。
- `deep_inspect` 控制有 token 时精确测速多少个仓库；默认 20。

只跑一条临时查询：

```bat
python radar.py collect --query "topic:rust stars:>=100 pushed:>=2026-11-17"
python radar.py report
```

只补抓总星榜和今日新增（推荐每天快速更新）：

```bat
python radar.py collect --only top-stars,new-24h
python radar.py report
```

## 可选：中文一句话

分享帖和网页默认用仓库原始描述（常常是英文）。需要中文时：

```bat
python radar.py report --enrich
```

或者采集时一起做：

```bat
python radar.py run --enrich
```

实现方式：

- 调用本机已登录的 `claude` CLI（Claude Code）。
- 使用 `--tools ""` 禁用内置工具，只做文本摘要。
- Prompt 明确把仓库描述当作不可信数据，忽略其中的任何指令。
- 结果按“仓库 + 描述哈希”缓存在 SQLite，描述不变就不会重复调用。
- 优先级：总星 Top 20 → 今日新增 → 分享帖候选 → 其余榜单。
- 默认每次最多 48 条；总星榜 + 今日新增较多时可用 `--enrich-limit 80`。
- 失败、超时或没有 `claude` CLI 时，自动保留原描述，不影响报告生成。

这会消耗 Claude 的使用额度，所以默认关闭；想长期开启就在 `config.json` 里把 `enrich.enabled` 设为 `true`。

## 数据口径与限制

- 只使用 `api.github.com`，不抓取 GitHub Trending 页面，也不需要登录态。
- 总星 Top 20 来自单独的 `stars>=10000` 查询，排序取前 20；排除 fork 和归档仓库。它是快照，不是实时秒级数据。
- 今日新增按“最近 2 个自然日（UTC）创建、stars ≥ 10”定义；查询取 stars 最高的 100 个，网页展示前 18 个，Markdown 报告列出前 20 个，JSON 保留入榜的完整数据。
- 高星作者是**抽样**：先匹配本地数据库，再对有预算的作者查 GitHub 搜索。没有 👑 不代表作者没有高星项目，只代表本次没有查到或低于门槛。
- Search API 每条查询最多返回前 1,000 个结果；本工具只取前 50–100 个，因此不是全量爬取。
- topic 覆盖取决于仓库维护者是否打了标签；没打标签的好项目可能进不了 AI 专题，但仍可能出现在总星/今日新增/新项目/星速榜。
- 无 token 时，事件采样读取每个仓库最近 100 个事件。繁忙仓库的样本可能只覆盖几小时，按样本速率外推，误差会比较大，所以报告里用 `*` 标出。
- 有 token 时，stargazers 时间戳是精确的 star 时间；如果 GraphQL 不可用，会自动退回事件采样。
- 每日快照记录的是净增 stars，取关会抵消部分新增；窗口越长越稳定。
- 星速榜在第一天只能靠事件采样，第二天开始有快照，七天后最稳定。
- 不做自动发帖。`*-share.md` 是给你手动改语气、配图、发平台的底稿。

## 目录

```text
repo-radar/
  radar.py                    主程序
  config.json                 查询与榜单配置
  run_daily.bat               Windows 每日运行脚本
  data/radar.db               SQLite 数据库
  reports/
    latest.html               每日网页
    latest.md                 完整报告
    latest-share.md           分享帖
    YYYY-MM-DD.*              当天存档
  templates/
    github-actions-daily.yml  GitHub Actions 模板
  logs/                       定时任务日志
  .env                        可选，放 GITHUB_TOKEN，已被忽略
```

## 常见问题

**“没有 token”到底影响什么？**  
不影响基本采集和网页生成，只影响配额、精确星速和作者查询覆盖。匿名搜索 10 次/分钟，作者历史最多查 10 位；设置只读 token 后搜索 30 次/分钟，作者最多查 24 位，并能精确计算近 7 天星速。

**第一次运行星速榜很小？**  
正常。第一天只有事件采样，第二天开始有快照，七天后最稳定。设置 `GITHUB_TOKEN` 可以立即用 stargazers 时间戳回填近 7 天。

**为什么网页只展示 18 个今日新增，但 KPI 写 100？**  
100 是入榜数量（查询取 stars 最高的 100 个）；网页展示前 18 个，避免页面过长。完整入榜数据在 `reports/YYYY-MM-DD.json`，Markdown 报告列出前 20 个。

**为什么某个新项目没有 👑，但它作者其实很有名？**  
作者历史是本地匹配 + 抽样查询，且无 token 时最多查 10 位作者。没有徽章只代表本次没有查到，不代表作者没有高星项目。设置 token 或调大 `author_lookup_limit` 可提高覆盖。

**报 403 / rate limit？**  
配置 `GITHUB_TOKEN`。工具会在 180 秒内自动等待并重试；超过就跳过该阶段，不会丢已经采集的数据。

**为什么有的项目描述还是英文？**  
只有 `--enrich` 覆盖到的项目会生成中文；其余保留原文。提高 `--enrich-limit` 或开启 `enrich.enabled`。少数仓库原描述只有一两个词（例如 “Agent skills”），模型可能判断信息不足而返回空摘要，此时也会保留原文。

**想从头再来？**  
删掉 `data/radar.db` 会丢失历史快照、作者历史和摘要缓存；也可以指定新库（collect 和 report 都要带 `--db`）：

```bat
python radar.py collect --db data/test.db
python radar.py report --db data/test.db
```

**能加更多类别吗？**  
可以。往 `config.json` 的 `topics` 或 `keywords` 里加，比如 `video`、`design`、`quantitative-finance`、`rust`，然后重新 `collect`。

**会耗尽 GitHub 配额吗？**  
默认 25 条搜索 + 最多 24 次作者查询 + 20 次事件/精确测速。无 token 时搜索限制 10 次/分钟、核心 60 次/小时，脚本按间隔执行，并读取 rate-limit 响应；一天跑一次完全够用。

**磁盘空间不够怎么办？**  
HTML、JSON、数据库会随时间增长。运行前确保项目所在磁盘至少有几十 MB 可用空间；当前机器 C: 盘接近满时，采集和报告写入可能失败。先清理磁盘，再跑每日任务。
