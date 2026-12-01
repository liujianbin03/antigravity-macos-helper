# Antigravity macOS Helper

 macOS 一键安装与网络修复伴侣工具，配合 [confeden/Antigravity (AI Unlocker)](https://github.com/confeden/Antigravity) 使用。

专门解决 macOS（特别是 macOS 15 Sequoia / macOS 26 Tahoe 及企业 VPN 环境）下使用 Google Antigravity 时的三大痛点：

1. **修复官方 macOS 安装脚本签名校验失败**：
   官方 `Установить.command` 将二进制放入 `.app` Bundle 后直接执行 `codesign --verify`，在较新 macOS 上会因缺少 Bundle 资源封套报错 `code has no resources but signature indicates they must be present`。本脚本在安装阶段自动执行 `--force --deep --sign -` 重签并移除 Quarantine 属性。
2. **修复企业全局 VPN / 新加坡分流出口仍报 `400 User location is not supported`**：
   当本机运行企业内网隧道（如 `utun` 接管路由，出口虽然显示在新加坡 SG 但被 Google 标记为 `CN`）时，AI Unlocker 会误以为「通过您的 VPN（через ваш VPN）」可用，且其强制绑定物理网卡 `en0` 的探测会报 `Network is unreachable`。本项目内置零依赖的 `sni_proxy.py`（监听 `127.0.0.1:53128`），仅将 Antigravity 的 3 个受限域名定向至可用解锁节点，其余流量完全直连。
3. **修复 macOS 日志监控路径不匹配**：
   Antigravity 桌面版在 macOS 下将日志写入 `~/Library/Logs/Antigravity/language_server.log`，而 AI Unlocker 默认监控 `~/Library/Application Support/Antigravity/logs/language_server.log`。本脚本自动建立软链接，使 AI Unlocker 实时感知模型响应状态。

---

## 一键安装 / Quick Start

在终端执行以下命令即可完成下载、签名修复、日志关联与后台开机自启服务配置：

```bash
git clone https://github.com/liujianbin03/antigravity-macos-helper.git
cd antigravity-macos-helper
bash install.sh
```

或者直接单行命令运行：

```bash
curl -fsSL https://raw.githubusercontent.com/liujianbin03/antigravity-macos-helper/main/install.sh | bash
```

### 首次安装后只需点一次：
安装完成后会自动弹出 **AI Unlocker** 窗口：
1. 点击顶部卡片的蓝色按钮 **«Включить всё»（开启全部）**（如果已开启则无需操作）。
   - *注：若 macOS 提示无权修改 `/Applications/Antigravity.app`，请在 **系统设置 → 隐私与安全性 → App 管理（App Management）** 中允许 **AI Unlocker** 或终端修改应用。*
2. 之后即可**直接关闭 AI Unlocker 窗口**。所有服务均已注册为 macOS `LaunchAgents` 开机自启守护进程，以后日常使用**直接打开 Antigravity 即可，无需每次启动解锁器**。

---

## 故障排除

### 之前可用，突然报 `400 User location is not supported`

如果 Antigravity 提示重试或新开对话，先查看 `~/Library/Logs/Antigravity/language_server.log`。如果其中有 `User location is not supported`，再查看最近的转发日志：

```bash
tail -n 60 "$HOME/.local/share/agunlocker/forwarder.log"
```

如果日志显示自定义代理（`свой прокси`）响应超时，随后路由切到了直连（`напрямую`），等正在运行的请求结束后，重启 AI Unlocker 的本地转发服务，让它重新选择线路：

```bash
launchctl kickstart -k "gui/$(id -u)/com.agunlocker.proxy"
```

看到转发日志重新选中 `свой прокси` 后，回到原对话点「重试」。这套步骤已在 Antigravity 2.36.0 的 macOS 桌面端验证，模型成功返回了回复。如果转发器反复切回直连，记下报错时间，并在提交 Issue 时附上故障前后的脱敏日志。

---

## AI Unlocker 俄语界面中文对照指南

### 1. 左侧导航栏
| 俄语 | 中文含义 | 说明 |
| :--- | :--- | :--- |
| **Обзор** | **概览（首页）** | 查看当前工作状态、核心总开关 |
| **Интеграция** | **集成** | 查看已识别到的 Antigravity 安装路径（支持手动添加路径） |
| **Настройки** | **设置** | 配置自己的 HTTP 代理、自定义 DNS 等高级项 |
| **Журнал** | **日志** | 查看补丁和代理运行的实时日志 |

### 2. 首页「Обзор」核心开关对照
- **Управление（控制）**
  - **Вход в аккаунт из-под санкций**（解除受限账号登录）：为客户端二进制打补丁（将 `ineligible` 替换为 `inexigible`，并将代理环境变量独立为 `AG_LS_PROXY`，不影响系统及 `git`/浏览器网络）。
  - **Обход ошибки 400**（绕过 400 地区错误）：总开关，启用本地代理分流服务。
  - **Автопатч**（自动补丁）：后台守护进程（`com.agunlocker.watchdog`），当 Antigravity 更新后自动重新打补丁。
- **Сеть и прокси（网络与代理）**
  - **Обход через DNS**（通过 DNS 绕过）：仅针对 Google AI 相关的域名做解锁解析。
  - **Локальный прокси**（本地代理）：在本机 `127.0.0.1:53129` 启动转发服务（`com.agunlocker.proxy`）。
  - **Свой HTTP-прокси**（使用自己的 HTTP 代理）：本工具自动将其配置为 `127.0.0.1:53128`（即本仓库的 `com.agunlocker.sniprx` 守护服务），请保持开启。

---

## 工作原理

```text
Antigravity.app (language_server)
   │  (环境变量 AG_LS_PROXY=http://127.0.0.1:53129)
   ▼
ag_proxy (127.0.0.1:53129, com.agunlocker.proxy)
   │  (首选路由: Свой прокси -> 127.0.0.1:53128)
   ▼
sni_proxy.py (127.0.0.1:53128, com.agunlocker.sniprx)
   ├─ 命中 daily-cloudcode-pa / cloudcode-pa / aicode.googleapis.com:443
   │    ──► 动态解析并走海外 SNI 解锁代理节点 (端到端 TLS 不解密、不装证书)
   └─ 其他域名
        ──► 直接放行
```

---

## 卸载 / Uninstall

如果需要移除本伴侣工具的 SNI 代理服务：

```bash
bash uninstall.sh
```

## 许可证说明 / License

本仓库仅包含独立编写的 macOS 辅助安装脚本与本地分流脚本，采用 [MIT License](./LICENSE) 开源；不包含 [confeden/Antigravity](https://github.com/confeden/Antigravity) 的任何源码或二进制文件（官方程序包在用户执行 `install.sh` 时直接从原仓库 GitHub Releases 下载）。
