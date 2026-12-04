# VektalNodes Auto Renew

基于 **GitHub Actions + Patchright + sing-box** 的 [VektalNodes](https://vektalnodes.in/) 免费服务器多账号定时自动续期工具。

适配 VektalNodes 官方 **48 小时活跃周期 + 48 小时免费恢复窗口**规则：自动通过独立代理登录客户端面板、勾选年龄与条款确认框、进入 `Renew Server` 检测状态，若已到期暂停则点击 `Renew for FREE` 恢复，并将结果与页面截图推送至 Telegram。

---

## 平台续期规则说明

- **免费活跃周期**：`48 小时（2 天）`，活跃期间显示 `Free renewal cycle is active`，不可提前续期。
- **免费恢复窗口**：周期到期后服务器状态变为 `suspended`，需在 **48 小时恢复窗口**内点击 `Renew for FREE`（费用 `0 Coins`）重新激活下一个 48 小时周期。
- **巡检频率**：默认每天巡检 2 次（北京时间 `11:43` 和 `23:43` 附近），到期后 1~12 小时内即可自动续上，兼顾低风控与防删机安全。

---

## 核心防风控特性

- **一账号一独立节点**：每个账号单独启动独立 `sing-box` 进程与临时浏览器上下文，用完即焚，零缓存交叉。
- **三重 IP 熔断保护**：
  1. 未配置 `node` 直接拦截，禁止直连。
  2. 代理出口 IP 与 GitHub Runner 真实 IP 一致时立即中止，防直连泄漏。
  3. **多账号出口 IP 去重熔断**：同次运行若发现两个账号解析出相同出口 IP，直接拦截后续账号并发送告警，防止多号同 IP 关联封禁。
- **反检测与拟人交互**：
  - 使用 `patchright` 规避常见自动化检测，禁用非代理 WebRTC UDP 防止真实 IP 泄漏。
  - 按账号固定专属桌面分辨率；支持按节点地区配置独立 `timezone` 与 `locale`。
  - 启动前随机延迟 1~8 分钟、账号乱序执行、账号间随机冷却 25~55 秒、模拟人工打字与自然导航点击。
- **安全勾选登录条款**：精准定位确认复选框，避免误点 `Terms / Privacy Policy` 外链，并确认 `Sign In` 按钮解锁后再提交。

---

## 项目目录结构

```text
.
├── .github/
│   └── workflows/
│       └── renew.yml          # GitHub Actions 定时任务（每天两次 + 手动触发）
├── main.py                    # 主控调度（随机延迟、IP 去重熔断、多账号串行）
├── proxy_manager.py           # sing-box 节点解析(vless/vmess/hy2/trojan/ss)与防泄漏校验
├── renew_worker.py            # Patchright 拟人化登录、勾选确认、自动续期与截图
├── notifier.py                # Telegram Bot 图文推送
├── requirements.txt           # Python 依赖
└── README.md
```

---

## 变量与配置详解

### 1. GitHub Secrets（进入仓库 Settings → Secrets and variables → Actions → Secrets）

| Secret 名称 | 必填 | 类型 | 默认值 | 说明 |
| :--- | :---: | :---: | :---: | :--- |
| `VEKTAL_ACCOUNTS` | **是** | JSON Array | 无 | 多账号配置数组，格式见下方说明 |
| `TG_BOT_TOKEN` | 否 | String | 空 | Telegram Bot Token（通过 `@BotFather` 获取），留空跳过推送 |
| `TG_CHAT_ID` | 否 | String | 空 | 接收推送的用户 ID 或群组 ID（通过 `@userinfobot` 获取） |

### 2. GitHub Variables / 运行时环境变量（可选）

进入仓库 **Settings → Secrets and variables → Actions → Variables** 按需配置：

| 变量名 | 类型 | 默认值 | 说明 |
| :--- | :---: | :---: | :--- |
| `NOTIFY_ONLY_ON_ACTION` | `"true"` / `"false"` | `"false"` | 设为 `"true"` 时，仅在**成功续期 (`RENEWED`)** 或 **异常失败 (`FAILED`)** 时发通知；处于活跃期 (`ACTIVE`) 静默不打扰。默认 `"false"` 每次均发截图 |
| `SKIP_JITTER` | `"true"` / `"false"` | `"false"` | 是否跳过启动前的 1~8 分钟随机延迟。定时任务默认 `false`；手动触发时可在弹窗中设为 `true` 立即执行 |

### 3. `VEKTAL_ACCOUNTS` 账号对象字段说明

`VEKTAL_ACCOUNTS` 必须是合法的 **JSON 数组**（`[ {...}, {...} ]`）：

| 字段名 | 必填 | 类型 | 默认值 | 说明 |
| :--- | :---: | :---: | :---: | :--- |
| `email` | **是** | String | 无 | VektalNodes 登录邮箱（代码也兼容写成 `username`） |
| `password` | **是** | String | 无 | VektalNodes 登录密码 |
| `node` | **是** | String | 无 | 该账号专属的代理节点分享链接（严禁留空，且多账号必须对应**不同落地 IP**）。支持 `vless://`、`vmess://`、`hy2://`、`hysteria2://`、`trojan://`、`ss://` |
| `name` | 否 | String | 同 `email` | 自定义账号备注名，用于日志与 Telegram 通知展示 |
| `timezone` | 否 | String | `"Asia/Singapore"` | 浏览器时区（IANA 格式，如 `Asia/Tokyo`、`Europe/Frankfurt`、`America/Los_Angeles`），**强烈建议与节点所在地一致** |
| `locale` | 否 | String | `"en-US"` | 浏览器语言环境（如 `en-US`、`en-GB`） |

### 4. `VEKTAL_ACCOUNTS` 完整配置示例

```json
[
  {
    "name": "账号1-SG",
    "email": "user1@example.com",
    "password": "your_password_1",
    "timezone": "Asia/Singapore",
    "locale": "en-US",
    "node": "vless://uuid-here@sg.example.com:443?security=reality&sni=[www.microsoft.com](https://www.microsoft.com)&fp=chrome&pbk=public_key_here&sid=short_id_here&type=tcp&flow=xtls-rprx-vision#SG-Node"
  },
  {
    "name": "账号2-JP",
    "email": "user2@example.com",
    "password": "your_password_2",
    "timezone": "Asia/Tokyo",
    "locale": "en-US",
    "node": "hy2://password-here@jp.example.com:443?sni=jp.example.com&insecure=0#JP-Node"
  },
  {
    "name": "账号3-US",
    "email": "user3@example.com",
    "password": "your_password_3",
    "timezone": "America/Los_Angeles",
    "locale": "en-US",
    "node": "vmess://eyJ2IjoiMiIsInBzIjoiVVMiLCJhZGQiOiJ1cy5leGFtcGxlLmNvbSIsInBvcnQiOiI0NDMiLCJpZCI6InV1aWQiLCJhaWQiOiIwIiwibmV0Ijoid3MiLCJ0eXBlIjoibm9uZSIsImhvc3QiOiJ1cy5leGFtcGxlLmNvbSIsInBhdGgiOiIvd3MiLCJ0bHMiOiJ0bHMifQ=="
  }
]
```

> **提示**：填入 GitHub Secret 前请检查 JSON 格式合法性（最后一项末尾不要多逗号）。

### 5. 支持的代理协议与参数

| 协议前缀 | 支持参数 |
| :--- | :--- |
| `vless://` | `flow`、`security` (`none`/`tls`/`reality`)、`sni`、`host`、`fp`（Reality 自动默认 `chrome`）、`pbk`、`sid`、`insecure`/`allowInsecure`、`type` (`tcp`/`ws`/`grpc`/`httpupgrade`)、`path`、`serviceName` |
| `vmess://` | 标准 Base64 JSON：`add`、`port`、`id`、`aid`、`scy`、`tls`、`sni`、`host`、`fp`、`allowInsecure`、`net` (`tcp`/`ws`/`grpc`/`httpupgrade`)、`path` |
| `hy2://` / `hysteria2://` | `sni`、`insecure`/`allowInsecure`、`obfs=salamander`、`obfs-password` |
| `trojan://` | `sni`、`host`、`fp`、`insecure`/`allowInsecure`、`type` (`tcp`/`ws`/`grpc`)、`path`、`serviceName` |
| `ss://` | 标准 Shadowsocks 及 SIP002 分享链接（自动解码加密方式与密码） |

---

## 部署与测试

1. **创建私有仓库**：将上述文件上传至私有仓库，配置好 GitHub Secrets。
2. **手动测试运行**：
   - 进入仓库顶部 **Actions** → 左侧点击 **VektalNodes Auto Renew**。
   - 点击右侧 **Run workflow**，保持 `skip_jitter` 为 `true`，点击绿色按钮立即执行。
   - 等待约 1~2 分钟，检查 Telegram 是否收到续期状态与页面截图。

---

## 常见问题排查

- **提示 `风控拦截：出口 IP (...) 与其他账号重复`**
  - 你的两个账号绑定的节点实际解析到了同一个落地 IP，脚本已主动阻断以防关联封号。请为其中一个账号更换不同出口 IP 的节点。
- **提示 `触发 Cloudflare 盾拦截`**
  - 当前代理节点 IP 已被 Cloudflare 标记为高风险，请更换纯净度更高的落地节点。
- **提示 `未能勾选年龄与条款确认复选框` 或 `Sign In 按钮仍处于禁用状态`**
  - 查看 Telegram 推送的截图，确认页面是否完整加载或前端改版导致复选框结构变化。
- **提示 `sing-box 启动超时或失败`**
  - 检查对应账号的节点链接是否有效、有无多余空格或不支持的冷门传输层参数。

---

## 注意事项

- 若你同时运行了 VektalNodes 的面板自动开机任务，请确保**同一账号在两个仓库里绑定同一个固定代理节点**（避免同一账号频繁在不同国家 IP 之间反复横跳，触发异地登录风控），且保持两个任务的定时 Cron 错开执行。
- 本项目仅供个人学习与自动化维护使用，请合理控制运行频率并遵守平台服务条款。
