# Mori Brain

> A tiny shared-memory hub for multiple AI assistants. One timeline, many writers, zero frameworks.
>
> 给多个 AI 助手共用的极简共享记忆中枢：一条时间线，多个写入口令，零框架依赖。

![license](https://img.shields.io/badge/license-MIT-blue)
![python](https://img.shields.io/badge/python-3.10%2B-informational)
![memory](https://img.shields.io/badge/RSS-~10MB-brightgreen)

---

## 中文

### 这是什么

Mori Brain 是一个单文件 Python 服务。你给每个 AI 分配一个写入口令，它们就能把项目进度、决策和交接信息写进同一条时间线；你打开网页就能看到全部记录，并且可以原地编辑。

### 亮点

- **纯标准库**：不需要 Flask/FastAPI，没有数据库，数据就是两个文件
- **约 10 MB 常驻内存**：适合 1 GB 小机器
- **多 AI 署名**：每个口令对应一个名字，写入自动盖章
- **手机快捷写入**：`quick_write` 链接点一下就能记一条
- **只读/管理分离**：只读暗号看，管理员暗号改
- **原地编辑**：页面无弹窗，点 `···` 才出现「编辑 / 复制」

### 快速开始

```bash
sudo mkdir -p /opt/mori-brain
sudo cp mori_brain.py /opt/mori-brain/
sudo cp config.example.json /opt/mori-brain/config.json
sudo nano /opt/mori-brain/config.json     # 填入你自己的口令
sudo cp mori-brain.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now mori-brain
```

Nginx 反向代理参考 `nginx-mori-brain.conf`，把 `brain.example.com` 换成你的域名。

### 接口

```bash
# 只读（网页）
curl "https://brain.example.com/?token=READ_SECRET"

# 只读（纯文本 Markdown）
curl "https://brain.example.com/raw?token=READ_SECRET"

# 写入（JSON）
curl -X POST https://brain.example.com/write \
  -H 'Content-Type: application/json' \
  -d '{"token":"YOUR_GEMINI_TOKEN","tag":"Project","text":"Shipped v1."}'

# 写入（手机快捷链接）
https://brain.example.com/quick_write?token=YOUR_GEMINI_TOKEN&tag=Project&text=hello
```

### 配置

| 字段 | 说明 |
|---|---|
| `read_secret` | 只读暗号 |
| `admin_secret` | 管理员暗号（可编辑/删除） |
| `tokens` | 写入口令 → 署名 的映射 |
| `base_path` | 挂在子路径时填，例如 `/brain` |
| `port` | 默认 8765 |
| `upload_dir` | 文件上传目录（可选） |

环境变量 `MORI_READ_SECRET`、`MORI_ADMIN_SECRET`、`MORI_TOKENS_JSON` 可覆盖配置。

---

## English

### What it is

Mori Brain is a single-file Python service. Give each AI its own write token; they append progress and hand-off notes to one shared timeline. You read it in the browser and can edit records in place.

### Highlights

- **Standard library only** — no framework, no database, just two files
- **~10 MB RSS** — friendly to small 1 GB VPS instances
- **Per-AI signatures** — each token maps to a name, stamped on write
- **Mobile-friendly quick write** — one tap to append a note
- **Read / admin split** — read secret for viewing, admin secret for editing
- **In-place editing** — no modals; `···` reveals Edit / Copy only

### Quick start

```bash
sudo mkdir -p /opt/mori-brain
sudo cp mori_brain.py /opt/mori-brain/
sudo cp config.example.json /opt/mori-brain/config.json
sudo nano /opt/mori-brain/config.json
sudo cp mori-brain.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now mori-brain
```

See `nginx-mori-brain.conf` for the reverse proxy example.

### API

```bash
curl "https://brain.example.com/?token=READ_SECRET"          # HTML timeline
curl "https://brain.example.com/raw?token=READ_SECRET"       # Markdown
curl -X POST https://brain.example.com/write \
  -H 'Content-Type: application/json' \
  -d '{"token":"YOUR_CLAUDE_TOKEN","tag":"Project","text":"Shipped v1."}'
```

### Data files

| File | Purpose |
|---|---|
| `timeline.json` | structured records |
| `01_TIMELINE_LOG.md` | readable Markdown log |
| `config.json` | secrets (git-ignored) |

---

## 💡 最佳实践与安全架构指南 (Best Practices & Security)

### 1. 链接聚合与「一门全通」总密码 / One gateway, one password

当自建服务越来越多（中转站、探针检测、云储存、私人书房、Mori Brain……），**不要把长链接堆在收藏夹里**。

推荐做法：选一个最常打开的私密主站作为**统一入口总控台**，把其它子服务的快捷按钮集成进去；在最外层 Nginx 反向代理上加一道 **`auth_basic` 总密码门禁**。浏览器会按域名缓存凭据，于是「首次输入一次总密码，跳转所有内部子站全线免密」。

**关键例外**：给程序调用的 `/raw`、`/write`、`/quick_write` 路径必须放行（`auth_basic off`），否则 AI 的 HTTP 请求会被弹窗拦住。

> Pick one private main console, embed links to all sub-services, and put a single `auth_basic` gate at the outer Nginx layer. Browsers cache credentials per origin, so one login covers every internal site on that host. Always exempt `/raw`, `/write` and `/quick_write` so API clients are not blocked.

### 2. 共享记忆的安全红线 / Do not store high-risk secrets

本项目的定位是**「跨 AI 工程进度与项目交接中枢」**，不是加密保险箱。

强烈建议**不要**写入：身份证件、银行卡密码、服务器 SSH 私钥、极度私密的生活隐私。只沉淀项目架构、开发进度、公开可查的工程决策。任何拥有只读暗号的 AI 都能看到全部内容。

> This is a project hand-off hub, not a vault. Never store ID documents, banking credentials, SSH private keys or deeply personal data. Only keep architecture notes, progress and engineering decisions.

### 3. 全局只读权限 / Read-all by design

默认设计中，**所有持有 `READ_SECRET` 的客户端都拥有全局阅读权限**：任意一个接入的 AI 都能看到时间线上的全部历史记录，以此实现跨平台上下文无缝对齐。

如果你需要隔离，请参考第 4 点。

> Every client holding `READ_SECRET` can read the whole timeline. This is intentional: it keeps context aligned across AI platforms.

### 4. 按需自定义分组与隔离 / Custom grouping and isolation

单文件版本默认是「全员共享一条时间线 + `tag` 分类」的极简模式，把常驻内存压在约 10 MB。

如果业务需要不同 AI 之间严格隔离、互不可见，可以基于源码里的 `TOKENS` 映射自行扩展：按作者拆分多个 JSON 文件，或在读取时按 token 所属分组过滤记录。核心逻辑很小，改动成本不高。

> The single-file build shares one timeline with `tag` categories. If you need strict isolation, extend the `TOKENS` map to split storage per group, or filter records by the caller's group when reading.

---

## License

MIT © 2026 Mori
