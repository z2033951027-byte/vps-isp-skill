# VPS ISP Skill 2.0

给 Codex 和兼容 Agent Skills 的工具使用的中文部署助手。准备一台可通过 SSH 管理的 Linux VPS 和一个 ISP 代理账号，就能生成一条固定走 ISP 的 AnyTLS 线路。无需自备域名或购买证书。

```text
Mihomo 客户端 ── AnyTLS ──▶ VPS 上的 sing-box ── 代理网关 ──▶ ISP 出口
```

客户端只保存入口凭据和证书指纹。上游不可用时，请求失败。生成的配置没有自动切到 VPS 直出的备用规则。这个约束只覆盖交给该配置的连接。

## 快速开始

在 [Releases](../../releases) 下载 vps-isp-2.0.0.zip，解压后把 vps-isp 文件夹放入 ~/.agents/skills/。如果已有同名目录，先在别处备份，避免覆盖本地修改。从源码安装则复制 [skills/vps-isp](skills/vps-isp) 整个目录。

新开 Codex 会话，发送这句话即可开始。

> $vps-isp 帮我给新 VPS 接入 ISP 出口，先检查环境并告诉我会开放哪个端口。账号和密码我自己在终端输入。

也可以直接在安装后的技能目录执行。将下方变量换成自己的服务器公网 IPv4。第二步会再次检查环境，输入 INSTALL 才会开始安装。

```sh
cd "$HOME/.agents/skills/vps-isp"
read -r VPS
python3 scripts/vps_isp.py plan "$VPS"
python3 scripts/vps_isp.py install "$VPS"
```

命令在自己的 Mac 或 Linux 电脑上运行。第一行 read 会等待你输入地址。使用自定义 SSH 密钥时，加上已配好的 `--ssh my-vps`。首次连接请先独立核对 SSH 主机指纹。不要把密码或私钥发到对话或 GitHub。

| 需要准备 | 要求 |
|---|---|
| 本机 | Python 3.9+、OpenSSH 和可用终端 |
| VPS | 公网 IPv4、Linux x86_64 或 arm64、systemd 252+、Python 3.9+、OpenSSL、curl、系统 CA，支持已验证的 root 密钥登录 |
| ISP | 网关、端口、协议、账号密码或源 IP 白名单。可选填写预期出口 IPv4，便于核对 |
| 网络 | VPS 能访问 GitHub、上游网关。网关允许到 Quad9 的 HTTPS 和 ipify。用户自行管理云安全组和本机防火墙 |

优先使用真正支持 TLS 的 HTTPS CONNECT 网关。仅支持 HTTP 或 SOCKS5 时，上游认证信息可能明文传输，知悉风险后才添加 `--allow-plain`。能代理 HTTPS 网站不代表网关本身启用了 TLS。

## 安装后得到什么

- 独立 systemd 服务、固定版本的 sing-box、随机入口密码、365 天自签证书和客户端证书指纹。优先找空闲 TCP 443，再试 18443、28443。不会接管已有网站。
- 配置目标域名通过 ISP 出口使用 Quad9 加密 DNS，客户端保留空闲会话。网关域名在安装时由 VPS 解析并固定一个 IPv4。
- 安装期间用临时客户端从 VPS 回环访问 ipify。出口不符或测试失败会尝试撤回新增服务。未指定固定出口时，仅检查返回公网 IPv4 且不同于入口。
- 本机私有目录 `~/.vps-isp/<VPS地址>/client.yaml` 是可导入 Mihomo 的本地配置文件，使用兼容 YAML 的 JSON 格式。另有撤回所需的 receipt.json。没有公网订阅链接。导入前先确认 MATCH 规则适合自己的流量范围。

请再从外部网络验证端口、客户端导入和实际出口。脚本不改现有客户端、网站、防火墙或 SSH 权限，不定时测速。不要为了运行脚本而放宽服务器登录策略。

| 进一步阅读 | 内容 |
|---|---|
| [自动部署与恢复](skills/vps-isp/references/automation.md) | 参数、权限、失败恢复、撤回与证书维护 |
| [手动部署](skills/vps-isp/references/deploy.md) | 独立模板和自有证书，适合不满足自动安装条件的主机 |
| [扩展方案](skills/vps-isp/references/options.md) | Hysteria 2 双出口、NGINX 共用 443、在线订阅和连接池设计，需单独配置 |
| [验收与排错](skills/vps-isp/references/verify.md) | 分段延迟、异常与断线验证 |

## 复测及边界

仅支持此配置下的 IPv4 TCP。真实延迟、出口归属及长期稳定性取决于供应商和路径。项目不出售节点，不附带账号或第三方二进制。

从源码根目录运行以下测试。PATH 中需要 sing-box 1.14.12、支持 -addext 的 OpenSSL 和 curl。另需 Mihomo 1.19.35，可通过 MIHOMO 指定可执行文件的绝对路径。

```sh
python3 -B tests/deploy.py
python3 -B tests/loopback.py --v2
python3 -B tests/loopback.py
```

macOS 隔离实测覆盖部署逻辑、配置解析、真实 AnyTLS 客户端与模拟 HTTPS 网关、错误认证、内网拦截和断线。负向测试可见预期握手错误。SSH、systemd、外部 DNS 和公网出口使用替身。HTTP、SOCKS5 仅完成配置检查。尚未在真实 Linux VPS 和商业 ISP 上验收，首次使用建议选择独立测试机。

原创文档、模板、脚本和测试采用 [MIT](LICENSE)。部署时从 [sing-box 官方发布页](https://github.com/SagerNet/sing-box/releases/tag/v1.14.12) 获取程序，第三方组件遵循各自许可。
