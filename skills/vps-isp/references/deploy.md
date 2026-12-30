# 单一 ISP 出口部署

适用 Linux、systemd、sing-box 1.14.x、支持 AnyTLS 的 Mihomo 和具备有效证书的 HTTPS 代理。入口与上游分别做 TLS 校验。默认只处理 IPv4 TCP。所有示例文件在工作副本中编辑。

## 1. 核对环境

用发行版包管理器或[官方安装说明](https://sing-box.sagernet.org/installation/package-manager/)获取匹配架构的程序，核对发布摘要，固定测试过的版本。检查安装包是否自动启动默认服务，避免占用原端口。只在本机查看以下输出。

```sh
uname -m
sing-box version
mihomo -v
ss -lntup
systemctl is-active nginx
```

核实域名 A 记录、是否存在不匹配的 AAAA、证书 SAN、完整证书链与续期方式。用已验证主机密钥的 SSH 通道传输文件。不要把密码放入 shell 参数、环境快照、终端历史或 Git。供应商使用源 IP 白名单时，确认登记的是 VPS 实际出站地址。

## 2. 在私有目录填值

先设 `umask 077`，将模板复制到仓库外。入口密码用密码管理器生成至少 32 字节随机值。用 JSON/YAML 序列化器处理特殊字符。禁止直接部署有 REPLACE 标记的文件。

| 位置 | 填写内容 |
|---|---|
| server.json 的 inbounds[0] | 试验保留回环地址。users[0].password 与客户端相同。证书和私钥改为受限目录的绝对路径 |
| outbounds[0] | server 填供应商接入网关的实际 IPv4，server_port 填其 TLS 代理端口。tls.server_name 必须匹配网关证书。用户名和密码只放在服务端 |
| route.rules | 补入本机公网地址、管理网段、云厂商特殊服务地址及真实上游地址的拒绝规则，放在允许 IPv4 前。按需限制目的端口 |
| client.yaml | server 和 sni 填入口域名，port 填对外 TCP 端口，mixed-port 选本机空闲端口。保留证书验证 |

网关 IP 与最终出口 IP 可能不同。模板使用 VPS 系统解析器，DNS 查询可能离开 ISP 路径。若要求 DNS 也经 ISP，先设计经同一出站的加密解析并验证无循环、无本地回退。未验证前不要宣称全流量同出口。拒绝解析到内网的地址，并验证送给上游的 CONNECT 目标是已检查的 IP。上游还应有独立的目的地址限制。

## 3. 先在回环测试

在各自设备的私有候选目录执行，客户端用独立数据目录。

```sh
sing-box check -c server.json
mihomo -t -d "$PWD" -f "$PWD/client.yaml"
```

先以专用非登录用户在 VPS 前台运行 `sing-box run -c server.json`。若管理策略允许转发，在客户端用现有 SSH 别名建立临时通道。

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:28443:127.0.0.1:18443 vps-test
```

仅将测试客户端的 server 改成 127.0.0.1、port 改成 28443，保留真实 SNI。执行 `mihomo -d "$PWD" -f "$PWD/client.yaml"`。按验收表验证。没有转发权限时在 VPS 上运行独立客户端直连回环端口，不放宽 SSH 权限。结束测试进程和通道后再启正式实例。

## 4. 持久化与放行

以下单元示例假定已创建专用用户 proxy-edge，二进制位置以实际为准。配置、证书和私钥由 root 持有，仅专用组可读，目录 0750、文件 0640。不要给服务用户整个证书库的读取权。

```ini
[Unit]
Description=Dedicated ISP egress
After=network-online.target
[Service]
User=proxy-edge
Group=proxy-edge
WorkingDirectory=/etc/proxy-edge
ExecStartPre=/usr/bin/sing-box check -c /etc/proxy-edge/server.json
ExecStart=/usr/bin/sing-box run -c /etc/proxy-edge/server.json
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
CapabilityBoundingSet=
[Install]
WantedBy=multi-user.target
```

独占高端口时将 listen 改为实际网卡的绑定地址，云主机有公网 NAT 时通常是私网地址。共用网站时保留回环。确认单元名未占用，保存为 /etc/systemd/system/proxy-edge.service。先核对云与主机的默认入站策略，防止启动即对所有来源开放。获准后执行以下步骤。

```sh
systemd-analyze verify /etc/systemd/system/proxy-edge.service
systemctl daemon-reload
systemctl start proxy-edge.service
systemctl is-active proxy-edge.service
```

核对实际监听，仅在云安全组和主机侧放行选定的入口 TCP 端口与必要来源。不要开放本地控制、DNS 或上游池端口。用外部测试客户端还原真实域名和对外端口，复验后再执行 `systemctl enable proxy-edge.service`。证书续期后先核对证书与私钥匹配、服务用户可读，再按维护窗口加载并用新连接验证。

参考 [AnyTLS 入站](https://sing-box.sagernet.org/configuration/inbound/anytls/)、[HTTP 出站](https://sing-box.sagernet.org/configuration/outbound/http/)、[路由动作](https://sing-box.sagernet.org/configuration/route/rule_action/) 和 [Mihomo AnyTLS](https://wiki.metacubex.one/config/proxies/anytls/)。
