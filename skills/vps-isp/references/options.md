# 可选架构

以下是扩展步骤，未包含在回环测试中。每次只引入一个变化。保留原服务与原客户端作为对照。

## Hysteria 2 同端口双用户

适用于明确要求同一 UDP 入口提供两种出口的场景。先用支持新版 ACL 的 Hysteria 2.14.x 核对 [服务配置](https://v2.hysteria.network/docs/advanced/Full-Server-Config/) 和 [ACL](https://v2.hysteria.network/docs/advanced/ACL/)。入口使用独立证书和 userpass 两个独立密码。客户端认证值按该版本的 username:password 格式生成。

1. 配置名为 isp 的 http 出站，http.url 使用 HTTPS 网关，用户名和密码各自按 URL 组件转义，insecure 保持 false。另配名为 native 的 direct 出站。将 isp 列在第一位，避免缺省采用直出。
2. 在 acl.rules 最前面拒绝回环、私网、链路本地、云元数据、管理地址和本机公网地址。覆盖 IPv4、IPv6 和解析后的地址。未验证这些规则时不要开放入口。
3. 接入下列顺序的规则。此片段只展示身份分流，不能单独部署。

```yaml
- outbound: reject
  match: auth.id == "via-isp" && proto == "udp"
- outbound: isp
  match: auth.id == "via-isp"
- outbound: native
  match: auth.id == "via-native"
- outbound: reject
  match: "true"
```

4. 分别执行 `hysteria acl test -c server.yaml --auth via-isp example.com:443` 和对应的 via-native、未知用户、私网目标测试，再从隔离客户端核对真实出口和错误密码。只放行所需 UDP 入口。客户端到 VPS 使用 UDP 不意味着上游 CONNECT 支持 UDP。

## 现有 HTTPS 网站共用 443

优先独立高端口。只有确实需要共用时，确认 NGINX 支持 [stream ssl_preread](https://nginx.org/en/docs/stream/ngx_stream_ssl_preread_module.html)。先在独立回环监听验证，不能让两个服务同时绑定同一地址的 TCP 443。

- 给 AnyTLS 使用专门的 SNI。stream 层读取 ClientHello 后按 SNI 转发原始 TLS 流。指定域名到 AnyTLS 回环入口，其他域名和无 SNI 保留原站点。下面的 map 放入 stream 上下文，server 中启用 ssl_preread on 和 proxy_pass $backend。
- 网站 TLS 移至单独回环端口，保留所有虚拟主机。若需保留来源 IP，发送端和接收端必须同时支持 PROXY protocol，仅信任本机转发层。不要把带 PROXY 头的字节直接交给不支持它的 TLS 入口。

```nginx
map $ssl_preread_server_name $backend {
    access.example.com 127.0.0.1:18443;
    default            127.0.0.1:19443;
}
```

变更前检查 IPv6、默认站点、HTTP/3、负载均衡和续证。先测备用监听的证书、原网站状态和访问来源。获准切换后执行 nginx -t，通过才 reload。若任一站点异常，整体恢复 stream 与原 HTTPS 监听配置并复验。共用端口不能按安全组区分 SNI。

## 分发与可选连接池

默认通过受控通道发单个客户端文件。必须自动更新时，用独立 HTTPS 路径和每设备可撤销凭据。只分发入口参数，禁止分发网关密码。关闭目录索引和缓存，在反向代理、CDN、访问与错误日志上检查脱敏。正确请求应返回预期内容摘要，错误及撤销凭据应被拒绝。验证订阅更新不依赖尚未加载的节点。

仅当上游建连耗时可重复测出且供应商允许时再试连接池。限制到回环、加入独立认证、控制并发和重试，避免重放业务数据。若接入本地池，需要分别配置本地及远端两段的认证和加密，仍须验证公网段 TLS。上游异常时禁止自动直出。
