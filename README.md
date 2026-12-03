# BIT Info Digest（北理校园信息聚合与智能过滤小工具）

自动跟踪你指定的**北京理工大学相关微信公众号**（学院、书院、校团委、图书馆、社团等）以及**教务部/校内官网**，通过「本地关键词规则 + 大模型（LLM）」自动过滤纯宣传、活动回顾、喜报、面向教师等低相关推文，保留值得关注的讲座、竞赛、招募、奖助与重要通知，并每天整理成一封排版清晰的 HTML 日报发送到个人邮箱。

---

## 核心特性

- **多渠道采集**：
  - 微信公众号：通过本地 Docker 部署的 [`we-mp-rss`](https://github.com/rachelos/we-mp-rss)（支持微信读书直连通道）输出 JSON/RSS 订阅源，自动识别每篇文章所属公众号名称。
  - 校内网站：内置北理工教务部官网（`jwb.bit.edu.cn`）通知公告与学科竞赛采集规则，可通过 CSS 选择器自由扩展任意学院/书院/图书馆官网。
- **两阶段智能过滤与摘要**：
  - 阶段 1：本地黑/白名单关键词预筛，省 Token 提速度。
  - 阶段 2：调用 OpenAI 兼容大模型 API（如 DeepSeek、通义千问、硅基流动等），结合个人画像精准识别纯宣传推送，输出星级评分、分类标签、精炼摘要、截止时间与面向人群（未填 API Key 时自动降级为纯规则模式）。
- **去重与邮件日报**：
  - SQLite 本地去重库，确保看过的通知绝不重复推送。
  - 移动端友好的 HTML 分类日报，底部附带「已自动过滤列表」供核对，避免误杀漏看。
- **微信读书浏览器自动保活 + 发信前实时同步 + 失效预警**：
  - 通过 `login_weread.bat` 用本机 Edge/Chrome 持久化配置登录一次 `weread.qq.com`（获取含 `wr_fp`/`wr_gid` 的完整浏览器指纹 Cookie），后续定时任务静默刷新并自动同步回 `we-mp-rss`；
  - 每次生成日报前自动触发一次 `we-mp-rss` 实时同步（`sync_before_fetch: true`），即使电脑休眠错过了 `we-mp-rss` 内置定时点，唤醒补跑时也能拉到最新推送；若登录态最终失效，会在邮件顶部发出醒目的红色提醒。
- **Windows 全自动定时运行**：
  - 一键注册 Windows 任务计划程序（支持错过自动补跑 `StartWhenAvailable` 及插电睡眠唤醒 `WakeToRun`）。

---

## 目录结构

```text
bit-info-digest/
├── config.example.yaml          # 配置模板（复制为 config.yaml 使用）
├── docker-compose.we-mp-rss.yml # we-mp-rss 一键部署配置（含国内镜像源与原生数据卷）
├── requirements.txt             # Python 依赖
├── run_digest.bat               # Windows 一键运行脚本
├── login_weread.bat             # 本机 Edge 扫码登录微信读书并同步完整 Cookie
├── register_task.ps1            # Windows 定时任务注册脚本（日报 + 自动保活）
├── src/
│   ├── main.py                  # 主流程与 CLI 入口
│   ├── models.py                # 数据结构定义
│   ├── storage.py               # SQLite 去重存储
│   ├── filter_llm.py            # 规则 + 大模型两阶段过滤与摘要
│   ├── keepalive.py             # 微信读书 Cookie 自动续期与状态检测
│   ├── mailer.py                # HTML 日报渲染与 SMTP 邮件发送
│   └── fetchers/
│       ├── rss_fetcher.py       # JSON Feed / RSS / Atom 采集器
│       └── web_fetcher.py       # 通用校内静态网页采集器
└── tests/
    └── test_pipeline.py         # 单元测试
```

---

## 快速开始

### 1. 安装 Python 依赖

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item config.example.yaml config.yaml
```

### 2. 启动微信公众号采集服务（`we-mp-rss`）

安装并启动 Docker Desktop 后，在项目目录执行：

```powershell
docker compose -f docker-compose.we-mp-rss.yml up -d
```

1. 浏览器访问 `http://localhost:8001`，使用默认账号登录（用户名 `admin`，默认密码 `admin@123`，登录后建议修改）。
2. 在后台点击 **「订阅管理」→「+ 订阅」** 搜索并添加你要跟踪的北理各公众号。
3. 运行项目根目录下的 **`login_weread.bat`**（或在 `we-mp-rss` 后台点击绿色「微信读书授权」），用微信扫码登录微信读书；使用 `login_weread.bat` 可通过本机 Edge 持久化配置自动保活完整 Cookie（含 `wr_fp`/`wr_gid`）。
4. 在左侧 **「消息任务」** 中新建定时同步任务：
   - Cron 表达式建议设为 `0 8,19 * * *`（每天早 8 点、晚 7 点各同步一次）；
   - 公众号留空（对全部公众号生效），状态设为启用；
   - 保存后执行一次 `docker restart we-mp-rss` 让调度器加载该任务。

### 3. 配置大模型 API 与邮箱

编辑本地 `config.yaml`（已被 `.gitignore` 忽略，不会提交到 Git）：

- `filter.user_profile`：按你的学院、年级与关注方向自定义筛选偏好。
- `filter.llm`：填入 DeepSeek / 通义千问 / 硅基流动等 OpenAI 兼容接口的 `base_url`、`model` 与 `api_key`（也支持通过环境变量 `BIT_DIGEST_LLM_API_KEY` 传入）。
- `email`：将 `enabled` 设为 `true`，填入 163 / QQ 邮箱及 **SMTP 授权码**（也支持通过环境变量 `BIT_DIGEST_SMTP_PASSWORD` 传入）。

### 4. 试运行与注册定时任务

```powershell
# 1. 试运行（不发邮件、不写入已读去重库，仅在 output/ 生成 HTML 预览）
.\run_digest.bat --dry-run

# 2. 正式运行一次（过滤并发送汇总邮件）
.\run_digest.bat

# 3. 仅测试微信读书 Cookie 自动续期
.\run_digest.bat --keepalive-only

# 4. 注册 Windows 每日定时任务（默认每天 20:00 发日报，07:50 & 18:50 自动续期）
.\register_task.ps1 -Time "20:00"
```

如需取消定时任务：

```powershell
Unregister-ScheduledTask -TaskName "BIT-Info-Digest-Daily","BIT-Info-Digest-Keepalive" -Confirm:$false
```

---

## 运行单元测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
