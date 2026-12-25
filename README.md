# Antigravity macOS Helper

macOS 安装和网络修复工具，配合 [AI Unlocker](https://github.com/confeden/Antigravity) 使用。在企业 VPN 环境中，Antigravity 的模型请求有时会在代理超时后切回 VPN，随后收到 `400 User location is not supported`。本工具将三个 Google AI 域名固定到自定义代理，超时时自动改试其他中继。

安装脚本还会为 AI Unlocker 的 macOS 应用包重新签名、移除隔离属性，并关联 Antigravity 的语言服务器日志，供 AI Unlocker 识别模型响应和地区错误。

## 一键安装 / Quick Start

安装默认使用已验证的 AI Unlocker `v2.36.0.1`。从仓库安装时，在终端执行以下命令。

```bash
git clone https://github.com/liujianbin03/antigravity-macos-helper.git
cd antigravity-macos-helper
bash install.sh
```

单行安装命令如下。

```bash
curl -fsSL https://raw.githubusercontent.com/liujianbin03/antigravity-macos-helper/main/install.sh | bash
```

首次安装后，在弹出的 AI Unlocker 窗口中点击 **«Включить всё»（开启全部）**。如果 macOS 提示缺少修改 Antigravity 的权限，可在「系统设置 → 隐私与安全性 → App 管理」中授权。此后可以关闭窗口，后台代理会在登录时由 macOS LaunchAgents 启动。

## 模型请求如何选路

```text
Antigravity language_server
  → AI Unlocker 本地转发器  127.0.0.1:53129
  → Helper 自定义代理      127.0.0.1:53128
  → GeoHide 中继           → Google AI
```

这条固定线路适用于以下三个 HTTPS 目标。

- `daily-cloudcode-pa.googleapis.com:443`
- `cloudcode-pa.googleapis.com:443`
- `aicode.googleapis.com:443`

安装程序将 AI Unlocker 的 `debug_route` 设为 `own`，关闭 VPN 自动选路，并禁用该版本可用于直连兜底的 DNS 提供者。本地中继端口仅接受上述三个域名的 443 连接，其他目标返回 403。这个限制只适用于经过该端口的流量。macOS 到中继的网络路径仍由系统路由决定，在企业网络中这段连接可能经过 VPN 隧道。

Helper 按目标域名独立评估 4 个 GeoHide 中继。活跃期间每 5 分钟验证 TLS 证书并测量握手耗时，连续空闲 15 分钟后暂停探测。探测只进行 TLS 握手，不发送账号或对话内容。证书异常的节点需通过后续验证才能重新参与选路。没有可用中继时返回 502，不回退直连。

macOS 每 5 秒检查上传队列和重传。发送队列持续积压且有效上传低于 16 KiB/s 或重传占比超过 15% 时，连续两个异常采样会让节点暂停接收新连接 10 分钟。连续六个异常采样后，如果有效上传仍低于 8 KiB/s 且有近期通过验证的备用节点，代理会断开该连接。客户端可能需要手动重试。单纯等待模型回复不会触发这项检测。

建立 TCP 连接时错开尝试多个节点。初始 TLS 握手超时或收到致命告警时，代理可以换节点重试完整且可安全重发的 ClientHello。代理不会重放已经发送的模型请求。已建立的会话中断后，由客户端决定是否重新发起请求。[GeoHide 节点清单](https://github.com/Internet-Helper/GeoHideDNS/blob/main/hosts/eu/hosts#L1-L20)

## 故障排除

如果所有候选中继都无法建立 TCP 连接，代理会返回 `502 Bad Gateway`。如果 CONNECT 已经成功、后续 TLS 握手全部失败，代理会关闭隧道。这两种情况都会结束当前连接，不会改走企业 VPN 出口。每个域名能否连通取决于现有中继对它的支持。例如，`daily-cloudcode-pa` 可用时，`cloudcode-pa` 仍可能握手失败。

三个日志分别记录模型错误、代理转发和中继选择，可以按报错时间对照查看。

```bash
tail -n 30 "$HOME/Library/Logs/Antigravity/language_server.log"
tail -n 60 "$HOME/.local/share/agunlocker/forwarder.log"
tail -n 60 "$HOME/.local/share/agunlocker/sni_proxy.log"
```

在 `forwarder.log` 中找具体请求的 `свой прокси -> 域名` 记录。在 `sni_proxy.log` 中，`outcome=selected` 表示采用了该中继，`outcome=failed` 和 `stage` 表示尝试失败及其发生阶段。

## AI Unlocker 俄语界面中文对照

| 俄语 | 中文 | 用途 |
| --- | --- | --- |
| Обзор | 概览 | 查看运行状态和总开关 |
| Интеграция | 集成 | 查看或手动添加 Antigravity 安装路径 |
| Настройки | 设置 | 查看自定义代理和 DNS 配置 |
| Журнал | 日志 | 查看运行日志 |
| Обход ошибки 400 | 绕过地区 400 | 启用本地代理分流 |
| Автопатч | 自动补丁 | Antigravity 更新后自动重新应用客户端补丁 |
| Локальный прокси | 本地代理 | AI Unlocker 的转发服务，监听 `127.0.0.1:53129` |
| Свой HTTP-прокси | 自定义 HTTP 代理 | 本工具的中继代理，监听 `127.0.0.1:53128` |

## 卸载 / Uninstall

在仓库目录执行卸载脚本。

```bash
bash uninstall.sh
```

卸载脚本会停止并移除 Helper 的中继服务，按安装前记录恢复由 Helper 管理的代理设置。AI Unlocker 本体可在其窗口关闭相关开关后另行移除。

## 许可证说明 / License

本仓库的 macOS 辅助脚本采用 MIT 许可证。AI Unlocker 由上游独立发布，安装时从其 GitHub Releases 下载。[MIT License](./LICENSE) · [confeden/Antigravity](https://github.com/confeden/Antigravity)
