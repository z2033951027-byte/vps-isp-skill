# VPS ISP Skill

让 AI 助手把一台 Linux VPS 接到指定的 ISP 代理出口，先在本地验证，再决定是否上线。适合使用 Codex 或其他兼容 Agent Skills 的工具管理自有服务器的人。

```text
Mihomo 客户端 ── AnyTLS ──▶ VPS 上的 sing-box ── HTTPS CONNECT ──▶ ISP 网关 ──▶ 目标网站
```

入口密码与上游凭据分开。客户端只拿入口密码，服务端模板没有直出备用路径。上游中断时，请求失败，避免业务悄悄切换到 VPS 的公网地址。

## 安装和使用

下载仓库 ZIP 并解压，在含 README.md 的目录执行以下命令。若目标已存在，先比较版本，避免覆盖本地修改。

```sh
mkdir -p "$HOME/.agents/skills"
test ! -e "$HOME/.agents/skills/vps-isp" && cp -R skills/vps-isp "$HOME/.agents/skills/"
```

新开 Codex 会话，按需发送以下任意一句。其他工具可直接导入 [skills/vps-isp](skills/vps-isp) 目录。

> $vps-isp 先只读核对我的 VPS 是否适合接 HTTPS ISP 网关，列出缺失条件。保留现有网站和代理。

> $vps-isp 生成仅监听回环的候选配置，告诉我在哪里填凭据。先不要开放公网端口。

> $vps-isp 帮我区分入口延迟、上游握手和网站响应耗时，不切节点。

## 内容与边界

| 指南 | 用途 |
|---|---|
| [Skill 入口](skills/vps-isp/SKILL.md) | 确定操作范围、上线顺序和停止条件 |
| [部署步骤](skills/vps-isp/references/deploy.md) | VPS 环境、证书、ISP 认证、客户端、systemd 与放行 |
| [可选架构](skills/vps-isp/references/options.md) | Hysteria 2 双出口、NGINX 共用 443、私有订阅和连接池取舍 |
| [验收与排错](skills/vps-isp/references/verify.md) | 出口核对、断线保护、延迟分段和回滚 |

主模板适用 IPv4 TCP 和支持 TLS 的 HTTP CONNECT 网关。默认 DNS 使用 VPS 系统解析器。仅提供 SOCKS5、明文 HTTP 或要求全程 UDP 的服务需要另行适配。仓库不提供服务器、代理账号、订阅或自动部署服务。请在授权环境内使用，勿提交真实配置或原始日志。

## 本地复测

需要 Python 3.9+、OpenSSL（支持 -addext）、curl、sing-box 与 mihomo。将程序放入 PATH，或通过 MIHOMO 指定客户端程序的绝对路径。使用未填入真实凭据的模板运行。

```sh
python3 tests/loopback.py
```

测试临时启动两个独立内核和一个模拟网关。正常情况下可见 9 行 PASS。拒绝错误证书和模拟断线时可能出现预期错误日志。临时证书和配置随测试结束清理。

已用 sing-box 1.14.12 与 Mihomo 1.19.35 在 macOS 完成回环测试。未验证真实供应商、Linux 服务上线、共用网站、Hysteria 2 分流或长期稳定性。示例地址和密码仅用于演示。

## 许可

原创文档、模板与测试采用 [MIT](LICENSE)。依赖程序由各自项目提供，遵循各自许可，本仓库不分发二进制文件。
