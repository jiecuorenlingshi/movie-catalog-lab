"""Point the whole public entry at a real domain.

Updates the three places that hard-code the public hostname, then prints the
DNS record and the VPS commands needed to finish the switch.

    python scripts/set_domain.py movie.example.com --dry-run
    python scripts/set_domain.py movie.example.com --apply
"""
import argparse
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
CADDY = ROOT / "deploy" / "caddy" / "Caddyfile"
NGINX = ROOT / "deploy" / "nginx" / "nginx.conf"
LAUNCHER = ROOT / "scripts" / "start_proxy.py"
DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")


def read(path):
    return path.read_text(encoding="utf-8")


def caddy_text(text, domain):
    lines, done = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if not done and stripped.endswith("{") and stripped != "{" and "{" not in stripped[:-1]:
            indent = line[:len(line) - len(line.lstrip())]
            line = f"{indent}{domain} {{"
            done = True
        lines.append(line)
    if not done:
        raise SystemExit("Caddyfile 里找不到站点块")
    return "\n".join(lines) + "\n"


def nginx_text(text, domain):
    pattern = re.compile(r"^(\s*server_name\s+).*?;\s*$", re.M)
    if len(pattern.findall(text)) < 2:
        raise SystemExit("nginx.conf 里找不到预期的 server_name 行")
    names = (f"127.0.0.1 localhost {domain} "
             r"~^10[.] ~^192[.]168[.] ~^172[.](1[6-9]|2[0-9]|3[01])[.]")

    def repl(match):
        return f"{match.group(1)}{names};"

    return pattern.sub(repl, text)


def launcher_text(text, domain):
    return re.sub(r'MOVIE_PUBLIC_HOSTS", "[^"]*"', f'MOVIE_PUBLIC_HOSTS", "<ENTRY_IP>,{domain}"', text)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("domain", help="例如 movie.example.com")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    domain = args.domain.strip().lower().rstrip(".")
    if not DOMAIN.match(domain) or domain.startswith("www."):
        raise SystemExit("域名格式不对（只要主机名，不带 https:// 或路径）")

    updates = {
        CADDY: caddy_text(read(CADDY), domain),
        NGINX: nginx_text(read(NGINX), domain),
        LAUNCHER: launcher_text(read(LAUNCHER), domain),
    }

    for path, text in updates.items():
        if args.dry_run:
            marker = [line for line in text.splitlines() if domain in line][:2]
            print(f"[dry-run] {path.relative_to(ROOT)}: {marker}")
        else:
            path.write_text(text, encoding="utf-8")
            print(f"updated {path.relative_to(ROOT)}")

    print(f"""
下一步：
1) DNS：在域名服务商添加 A 记录
     {domain}  ->  <ENTRY_IP>
2) 生效检查（本机）：nslookup {domain} 8.8.8.8
3) 分发 Caddy 配置并重启（本机执行）：
     scp -i %USERPROFILE%\\.ssh\\id_ed25519 deploy/caddy/Caddyfile root@100.73.184.40:/etc/caddy/Caddyfile
     ssh -i %USERPROFILE%\\.ssh\\id_ed25519 root@100.73.184.40 "systemctl restart caddy && sleep 8 && tail -5 /var/lib/caddy/logs/movie.log"
4) 重启本机入口：先停掉旧的，再双击 启动反向代理版.cmd
5) 验收：
     curl -I https://{domain}/          # 期望 200 + strict-transport-security
     curl -s https://{domain}/api/bootstrap -H "Origin: https://{domain}"   # 期望 setup_allowed:false
""")


if __name__ == "__main__":
    main()
