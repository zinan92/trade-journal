# Trade Journal 线上部署指南（与 `xuanti.park-ai-intel.com` 同款架构）

采用与 **选题工作台（`xuanti.park-ai-intel.com`）完全一致的 Ubuntu + systemd + Caddy 方案**，直接复用现有云服务器（不新增服务器费用，不覆盖现有 `xuanti` 配置）：

- 进程监听：`127.0.0.1:8796`（`systemd` 守护，独立系统用户 `tradejournal`）
- 数据持久化：`/var/lib/trade-journal/journal.db` + `/var/lib/trade-journal/media/`（含每日 03:10 自动备份，保留 14 天）
- 域名与 HTTPS：`journal.park-ai-intel.com` → Caddy 自动申请 HTTPS 证书并反代到 `127.0.0.1:8796`
- 权限模型：设置 `TRADE_JOURNAL_ADMIN_PASSWORD` 后，**访客自动进入公开只读围观模式**（可看全部 K 线、体温计、事件日历、盘前计划与复盘文章，不能编辑/删除/调用 AI）；管理员点右上角 **`🔒 登录`** 输入密码即可进入可写入 + AI 完整版。

## 3 步上线

### 1. 配一条 DNS 解析
在域名 DNS 面板为 `journal.park-ai-intel.com` 添加一条 `A` 记录（或 `CNAME`），指向当前跑 `xuanti.park-ai-intel.com` 的同一台服务器 IP。

### 2. 在服务器上跑一键安装脚本
SSH 登录现有服务器（root）：

```bash
git clone https://github.com/zinan92/trade-journal.git /opt/trade-journal
DOMAIN=journal.park-ai-intel.com bash /opt/trade-journal/deploy/setup.sh
```

脚本会自动创建 `tradejournal` 用户、建 `.venv`、装 `systemd` 服务、追加 `journal.park-ai-intel.com` 到 `/etc/caddy/Caddyfile`（保留原 `xuanti` 配置）并 reload Caddy。

### 3. 设置管理员密码并启动
```bash
nano /etc/trade-journal.env
# 至少修改：
# TRADE_JOURNAL_ADMIN_PASSWORD=你的强密码
# （可选）GOOGLE_API_KEY=你的GeminiKey
systemctl restart trade-journal
curl -fsS https://journal.park-ai-intel.com/healthz
```

### （可选）把本机 Mac 的历史复盘和铁律迁移到线上
```bash
scp ~/.trade-journal/journal.db root@<服务器IP>:/var/lib/trade-journal/journal.db
scp -r ~/.trade-journal/media/* root@<服务器IP>:/var/lib/trade-journal/media/ 2>/dev/null || true
ssh root@<服务器IP> "chown -R tradejournal:tradejournal /var/lib/trade-journal && systemctl restart trade-journal"
```
