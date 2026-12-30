"""VPS ISP 2.0. A local SSH client and a self-contained remote installer."""

import argparse
import copy
import getpass
import hashlib
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import ssl
import subprocess as sp
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path("/opt/vps-isp-v2")
UNIT = Path("/etc/systemd/system/vps-isp-v2.service")
VERSION = "1.14.12"
DIGEST = {
    "amd64": "46c37c49897680f296d2af2b142ddc02fce6f9db139ffbf51b61389f6c22be2a",
    "arm64": "7dcf7445d816d8a0069255625a70836bb1ff5750c7422d8a13ce74c0a3a19ff6",
}
FILES = ("sing-box", "server.json", "server.key", "server.crt", "client.yaml")
SNI = "access.example.com"


class InputError(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise InputError(reason)


def public(value):
    ip = ipaddress.IPv4Address(value)
    require(
        ip.is_global and not ip.is_multicast and not ip.is_reserved, "需要公网 IPv4"
    )
    return str(ip)


def valid_host(name):
    try:
        return public(name)
    except ValueError:
        require(
            isinstance(name, str)
            and len(name) <= 253
            and re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", name)
            and not name.split(".")[-1].isdigit()
            and all(
                len(x) <= 63 and not x.startswith("-") and not x.endswith("-")
                for x in name.split(".")
            ),
            "无效网关地址",
        )
        return name


def validate(d):
    public(d["host"])
    valid_host(d["gateway"])
    require(d["kind"] in ("https", "http", "socks5"), "未知协议")
    require(d["kind"] == "https" or d.get("allow_plain"), "明文上游必须明确授权")
    require(
        type(d["gateway_port"]) is int and 0 < d["gateway_port"] <= 65535,
        "网关端口无效",
    )
    if d.get("name"):
        valid_host(d["name"])
    if d.get("expected"):
        public(d["expected"])
    require(bool(d["user"]) == bool(d["password"]), "账号密码需要成对提供")
    for k in ("user", "password"):
        v = d[k]
        require(
            isinstance(v, str)
            and len(v.encode()) <= 255
            and all(c.isprintable() for c in v),
            "凭据信息无效",
        )
    require(d["kind"] == "socks5" or ":" not in d["user"], "HTTP 用户名不能含冒号")


def settings(template, d, ip, port, secret):
    cfg = copy.deepcopy(template)
    inbound = cfg["inbounds"][0]
    inbound.update(listen="0.0.0.0", listen_port=port)
    inbound["users"][0]["password"] = secret
    out = {
        "tag": "isp",
        "server": ip,
        "server_port": d["gateway_port"],
        "type": "socks" if d["kind"] == "socks5" else "http",
    }
    if d["user"]:
        out.update(username=d["user"], password=d["password"])
    if d["kind"] == "https":
        out["tls"] = {"enabled": True, "server_name": d.get("name") or d["gateway"]}
    if d["kind"] == "socks5":
        out.update(version="5", network="tcp")
    cfg["outbounds"] = [out]
    cfg["dns"] = {
        "servers": [
            {
                "type": "https",
                "tag": "secure",
                "server": "9.9.9.9",
                "server_port": 443,
                "tls": {"enabled": True, "server_name": "dns.quad9.net"},
                "detour": "isp",
            }
        ],
        "final": "secure",
    }
    rules = cfg["route"]["rules"]
    after_resolve = next(i for i, r in enumerate(rules) if r["action"] == "resolve") + 1
    rules.insert(
        after_resolve, {"ip_cidr": [ip + "/32", d["host"] + "/32"], "action": "reject"}
    )
    return cfg


def profile(host, port, secret, cert):
    pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert)).hexdigest()
    node = {
        "name": "ISP",
        "type": "anytls",
        "server": host,
        "port": port,
        "sni": SNI,
        "password": secret,
        "fingerprint": pin,
        "skip-cert-verify": False,
        "udp": False,
        "idle-session-timeout": 90,
        "min-idle-session": 1,
    }
    return {
        "mode": "rule",
        "allow-lan": False,
        "proxies": [node],
        "rules": ["MATCH,ISP"],
    }


def run(*cmd, timeout=35):
    return sp.run(
        cmd, capture_output=True, check=True, timeout=timeout, stdin=sp.DEVNULL
    ).stdout


def unit_text(port):
    cap = "CAP_NET_BIND_SERVICE" if port < 1024 else ""
    return f"""[Unit]
Description=VPS ISP v2
After=network-online.target
[Service]
DynamicUser=yes
LoadCredential=server.key:{ROOT}/server.key
LoadCredential=server.crt:{ROOT}/server.crt
LoadCredential=server.json:{ROOT}/server.json
WorkingDirectory=%d
ExecStart={ROOT}/sing-box run -c %d/server.json
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
CapabilityBoundingSet={cap}
AmbientCapabilities={cap}
UMask=0077
[Install]
WantedBy=multi-user.target
"""


def available(port):
    try:
        with socket.socket() as s:
            s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False


def choose():
    for p in (443, 18443, 28443):
        if available(p):
            return p
    raise ValueError("没有空闲候选端口")


def fetch(folder, arch):
    stem = f"sing-box-{VERSION}-linux-{arch}"
    url = f"https://github.com/SagerNet/sing-box/releases/download/v{VERSION}/{stem}.tar.gz"
    with tempfile.TemporaryFile() as buf:
        with urllib.request.urlopen(url, timeout=40) as src:
            shutil.copyfileobj(src, buf)
        buf.seek(0)
        require(hashlib.sha256(buf.read()).hexdigest() == DIGEST[arch], "下载摘要不符")
        buf.seek(0)
        with tarfile.open(fileobj=buf, mode="r:gz") as tar:
            member = tar.getmember(stem + "/sing-box")
            require(member.isfile(), "无效程序包")
            with (folder / "sing-box").open("xb") as dest:
                shutil.copyfileobj(tar.extractfile(member), dest)
    (folder / "sing-box").chmod(0o755)


def keypair(folder):
    run(
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        folder / "server.key",
        "-out",
        folder / "server.crt",
        "-subj",
        "/CN=" + SNI,
        "-addext",
        "subjectAltName=DNS:" + SNI,
        "-days",
        "365",
    )


def probe(folder, expected):
    # Independent client. Always connect to the newly created loopback endpoint.
    node = json.loads((folder / "client.yaml").read_text())["proxies"][0]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
    cfg = {
        "inbounds": [{"type": "mixed", "listen": "127.0.0.1", "listen_port": p}],
        "outbounds": [
            {
                "type": "anytls",
                "server": "127.0.0.1",
                "server_port": node["port"],
                "password": node["password"],
                "tls": {
                    "enabled": True,
                    "server_name": SNI,
                    "certificate_path": str(folder / "server.crt"),
                },
            }
        ],
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "client.json"
        path.write_text(json.dumps(cfg))
        client = sp.Popen(
            [folder / "sing-box", "run", "-c", path],
            stdout=sp.DEVNULL,
            stderr=sp.DEVNULL,
        )
        try:
            time.sleep(0.8)
            require(client.poll() is None, "测试客户端未启动")
            result = (
                run(
                    "curl",
                    "-qfsS",
                    "--max-time",
                    "18",
                    "--noproxy",
                    "",
                    "-x",
                    f"http://127.0.0.1:{p}",
                    "https://api.ipify.org",
                )
                .decode()
                .strip()
            )
            require(client.poll() is None, "测试客户端异常退出")
            observed = public(result)
            require(
                observed != node["server"] and (not expected or observed == expected),
                "出口不符",
            )
        finally:
            client.terminate()
            client.wait(timeout=5)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect():
    require(platform.system() == "Linux" and os.geteuid() == 0, "需要 Linux root 权限")
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine())
    require(
        arch
        and all(
            shutil.which(x) for x in ("openssl", "curl", "systemctl", "systemd-analyze")
        ),
        "架构或依赖不符",
    )
    require(int(run("systemctl", "--version").split()[1]) >= 252, "需要 systemd 252+")
    require(Path("/run/systemd/system").is_dir(), "systemd 未运行")
    return arch


def load_state():
    try:
        return run("systemctl", "show", "-p", "LoadState", "--value", UNIT.name).strip()
    except sp.CalledProcessError as exc:
        if exc.returncode == 4 and exc.stdout.strip() == b"not-found":
            return b"not-found"
        raise


def free_install():
    require(
        not any(os.path.lexists(p) for p in (ROOT, UNIT))
        and load_state() == b"not-found",
        "同名单元或目录已存在，拒绝覆盖",
    )


def owned(token):
    require(
        ROOT.is_dir() and not ROOT.is_symlink() and not UNIT.is_symlink(),
        "缺少受管实例",
    )
    manifest = json.loads((ROOT / "receipt").read_text())
    require(secrets.compare_digest(manifest["id"], token), "部署编号不匹配")
    paths = [ROOT / f for f in FILES] + [UNIT]
    require(
        all(
            not f.is_symlink() and digest(f) == manifest["files"][f.name] for f in paths
        ),
        "文件已变动，停止自动操作",
    )
    return json.loads((ROOT / "client.yaml").read_text())


def undo(unit_created, created):
    require(
        not ROOT.is_symlink() and set(ROOT.iterdir()) <= set(created),
        "目录有额外内容，保留所有文件并停止撤回",
    )
    if unit_created:
        state = load_state()
        if state != b"not-found":
            run("systemctl", "disable", "--now", UNIT.name)
        UNIT.unlink()
        run("systemctl", "daemon-reload")
    for path in created:
        path.unlink(missing_ok=True)
    ROOT.rmdir()


def install(d, template, arch):
    validate(d)
    free_install()
    port = choose()
    require(port == d["port"], "端口状态变化，请重新检查")
    ip = public(socket.gethostbyname(d["gateway"]))
    require(ip != d["host"], "网关不能指向入口")
    secret = secrets.token_urlsafe(32)
    cfg = settings(template, d, ip, port, secret)
    created = []
    unit_created = False
    ROOT.mkdir(mode=0o700)
    try:
        with tempfile.TemporaryDirectory(dir=ROOT) as stage:
            folder = Path(stage)
            fetch(folder, arch)
            keypair(folder)
            client = profile(
                d["host"], port, secret, (folder / "server.crt").read_text()
            )
            (folder / "client.yaml").write_text(json.dumps(client, indent=2))
            (folder / "server.json").write_text(json.dumps(cfg))
            run(
                folder / "sing-box", "check", "-D", folder, "-c", folder / "server.json"
            )
            for f in FILES:
                dest = ROOT / f
                (folder / f).rename(dest)
                created.append(dest)
        ROOT.chmod(0o711)
        with UNIT.open("x") as file:
            unit_created = True
            file.write(unit_text(port))
        UNIT.chmod(0o644)
        run("systemd-analyze", "verify", UNIT)
        receipt = ROOT / "receipt"
        created.append(receipt)
        receipt.write_text(
            json.dumps(
                {
                    "id": d["id"],
                    "files": {x.name: digest(x) for x in created[:-1] + [UNIT]},
                }
            )
        )
        run("systemctl", "daemon-reload")
        run("systemctl", "start", UNIT.name)
        run("systemctl", "is-active", UNIT.name)
        probe(ROOT, d.get("expected"))
        run("systemctl", "enable", UNIT.name)
        return client
    except BaseException:
        try:
            undo(unit_created, created)
        except Exception:  # noqa: BLE001 - never expose command output
            raise RuntimeError("回滚未完成，保留部署编号并核查专用目录与单元") from None
        raise


def remote():
    import fcntl

    os.umask(0o077)
    os.environ["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    d = json.load(sys.stdin)
    require(sys.version_info >= (3, 9), "需要 Python 3.9 或更新版本")
    arch = inspect()
    action = d["action"]
    if action == "plan":
        free_install()
        return {"port": choose(), "arch": arch}
    require(re.fullmatch("[a-f0-9]{32}", d["id"]), "无效部署编号")
    with open("/run/vps-isp-v2.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == "install":
            return install(d, d["template"], arch)
        client = owned(d["id"])
        require(client["proxies"][0]["server"] == d["host"], "实例地址不匹配")
        if action == "rollback":
            undo(True, [ROOT / f for f in (*FILES, "receipt")])
            return {"removed": True}
        require(action == "recover", "未知动作")
        run("systemctl", "is-active", UNIT.name)
        return client


def report():
    try:
        print(json.dumps({"ok": remote()}))
    except Exception as exc:  # noqa: BLE001 - redact remote diagnostics
        msg = "操作未确认，请检查系统依赖、网络及同名资源"
        if type(exc) in (InputError, RuntimeError):
            msg = str(exc)
        if isinstance(exc, sp.CalledProcessError):
            msg = "执行失败 " + Path(exc.cmd[0]).name + "，检查依赖、配置或 ISP 连通性"
        if isinstance(exc, BlockingIOError):
            msg = "另一个部署操作正在运行"
        print(json.dumps({"error": msg}))


def transport(target, port, data):
    code = Path(__file__).read_bytes()
    loader = (
        "python3 -I -B -c 'import sys;exec(sys.stdin.buffer.read("
        + str(len(code))
        + "));report()'"
    )
    cmd = [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ForwardAgent=no",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ControlMaster=no",
        "-o",
        "ControlPath=none",
    ]
    if port:
        cmd.extend(["-p", str(port)])
    effective = run(*cmd, "-G", "--", target).decode()
    opts = dict(x.split(" ", 1) for x in effective.splitlines() if " " in x)
    require(
        opts.get("hostname") == public(data["host"]) and opts.get("user") == "root",
        "SSH 主机或用户不匹配，请核对别名",
    )
    cmd.extend(["-o", "HostName=" + data["host"], "-l", "root", "--", target, loader])
    res = sp.run(
        cmd,
        input=code + json.dumps(data).encode(),
        capture_output=True,
        timeout=300,
        check=False,
    )
    if res.returncode:
        raise RuntimeError(
            "SSH 执行未确认。核对主机密钥、登录方式和部署编号，避免重复安装"
        )
    result = json.loads(res.stdout)
    if "error" in result:
        raise RuntimeError(result["error"])
    return result["ok"]


def write_private(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())


def main():
    parser = argparse.ArgumentParser(description="AnyTLS → ISP 部署助手")
    parser.add_argument("action", choices=["plan", "install", "recover", "rollback"])
    parser.add_argument("host", help="VPS 公网 IPv4")
    parser.add_argument("--ssh", help="已验证的 root SSH 别名")
    parser.add_argument("--ssh-port", type=int)
    parser.add_argument("--output", type=Path, default=Path.home() / ".vps-isp")
    parser.add_argument(
        "--allow-plain", action="store_true", help="允许上游明文 HTTP 或 SOCKS5"
    )
    parser.add_argument("--yes", action="store_true", help="确认撤回对应部署")
    args = parser.parse_args()
    host = public(args.host)
    require(
        not args.ssh or re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", args.ssh),
        "需要 SSH 别名",
    )
    require(args.ssh_port is None or 0 < args.ssh_port <= 65535, "SSH 端口无效")

    def send(d):
        return transport(args.ssh or "root@" + host, args.ssh_port, dict(d, host=host))

    base = args.output.expanduser().resolve()
    require(
        Path(__file__).resolve().parents[1] not in (base, *base.parents),
        "输出必须位于技能目录之外",
    )
    dest = base / host
    receipt = dest / "receipt.json"
    if args.action in ("plan", "install"):
        plan = send({"action": "plan"})
        print("系统检查通过，候选 TCP 端口", plan["port"], "架构", plan["arch"])
        if args.action == "plan":
            return
        require(sys.stdin.isatty(), "请在自己的交互终端录入凭据")
        require(not dest.exists(), "已有本地交付目录，请先核对原部署")
        kind = (
            input("上游类型 [https/http/socks5，默认 https] ").strip().lower()
            or "https"
        )
        gateway = input("ISP 网关 IPv4 或域名 ").strip()
        gateway_port = int(input("ISP 端口 "))
        name = (
            input("网关 TLS 证书名 [默认与网关一致] ").strip()
            if kind == "https"
            else ""
        )
        user = getpass.getpass("ISP 用户名 [白名单可留空] ")
        password = getpass.getpass("ISP 密码 ") if user else ""
        expected = input("预期出口 IPv4 [动态出口留空] ").strip()
        data = {
            "action": "install",
            "id": secrets.token_hex(16),
            "host": host,
            "port": plan["port"],
            "kind": kind,
            "gateway": gateway,
            "gateway_port": gateway_port,
            "name": name,
            "user": user,
            "password": password,
            "expected": expected,
            "allow_plain": args.allow_plain,
        }
        validate(data)
        data["template"] = json.loads(
            (Path(__file__).resolve().parents[1] / "assets/server.json").read_text()
        )
        if kind != "https":
            print("警告：上游链路可能泄露认证信息及未加密流量。")
        require(
            input(
                f"将在 {host} 安装独立服务并监听所有 IPv4 TCP {plan['port']}，经 ISP 查询出口。输入 INSTALL 确认 "
            )
            == "INSTALL",
            "已取消",
        )
        dest.mkdir(mode=0o700, parents=True)
        write_private(receipt, {"id": data["id"]})
        result = send(data)
    else:
        require(
            not dest.is_symlink()
            and dest.stat().st_uid == os.getuid()
            and not dest.stat().st_mode & 0o077,
            "交付目录权限异常",
        )
        token = json.loads(receipt.read_text())["id"]
        if args.action == "rollback":
            require(args.yes, "核实后添加 --yes 撤回本次服务")
        result = send({"action": args.action, "id": token})
        if args.action == "rollback":
            print("已撤回专用单元和文件，保留本地记录。请单独核对云防火墙。")
            return
    path = dest / "client.yaml"
    if path.exists():
        path = dest / ("recovered-" + secrets.token_hex(4) + ".yaml")
    write_private(path, result)
    print("已保存至私有交付目录", path.name, "。请单独验证公网访问与客户端出口。")


if __name__ == "__main__" and "__file__" in globals():
    try:
        main()
    except (RuntimeError, KeyboardInterrupt, InputError) as exc:
        sys.exit(str(exc) or "操作中断，先核对部署状态")
    except Exception:  # noqa: BLE001 - credentials may appear in parser exceptions
        sys.exit(
            "操作未确认。请核对参数、SSH、目录权限或网络。已有部署记录时先用 recover。"
        )
