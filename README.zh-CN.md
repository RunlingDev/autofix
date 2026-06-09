# Autofix

Autofix 是一个面向 GitHub issue 的轻量级 Codex 自动修复 webhook 服务。把这份源码文件夹放进目标仓库，配置环境文件并安装 systemd 服务后，GitHub issue 事件就可以触发 Codex 创建实现分支和 pull request。

## 功能

- 在 `/autofix/github/issues` 接收 GitHub 仓库 webhook 事件。
- 当新 issue 创建或 issue 被打上 `autofix` 标签时，启动一个无人值守的 `codex exec` 任务。
- 在 `chore/autofix/logs/` 下记录 Codex JSONL 日志和会话元数据。
- 当 PR 收到评论或 review 反馈时，恢复已记录的 Codex 会话继续处理。
- 避免把密钥、日志、生成的 Codex 规则和运行时文件提交进 Git。

## 仓库结构

```text
chore/autofix/
  .env.example
  DEPLOYMENT.md
  codex-prompt.md
  install.sh
  listener.py
  tail_logs.py
```

## 环境要求

- 带 `systemd` 的 Linux 主机。
- Python 3.11 或更新版本。
- 已安装并完成认证的 `codex` CLI。
- 已安装并完成认证、且有目标 GitHub 仓库权限的 `gh` CLI。
- `git`、`curl`，以及通过 `docker compose` 或 `docker-compose` 提供的 Docker Compose。
- 一个 GitHub 仓库 webhook secret。
- 可选：用于 GitHub 网络访问的 `HTTPS_PROXY`。

## 安装

Autofix 的使用方式是把这份源码文件夹放到要使用的目标仓库中。推荐路径为：

```text
<target-repository>/chore/autofix/
```

然后在目标仓库中配置并安装：

```bash
cp chore/autofix/.env.example chore/autofix/.env
$EDITOR chore/autofix/.env
sudo chmod +x chore/autofix/install.sh
sudo chore/autofix/install.sh
```

至少需要配置：

```bash
AUTOFIX_WEBHOOK_SECRET="replace-with-a-long-random-webhook-secret"
AUTOFIX_GITHUB_REPO="RunlingDev/autofix"
```

如果把 Autofix 安装到其他仓库，请把 `AUTOFIX_GITHUB_REPO` 改成对应仓库名，例如 `owner/repository`。

安装脚本会写入：

- `/etc/systemd/system/autofix.service`
- 目标仓库中的 `.codex/execpolicy/autofix.rules`

服务会加载 `chore/autofix/.env`，并启动 `chore/autofix/listener.py`。

## GitHub Webhook

在 GitHub 中创建 repository webhook：

- Payload URL：`https://<your-host>/autofix/github/issues`
- Content type：`application/json`
- Secret：与 `AUTOFIX_WEBHOOK_SECRET` 相同
- Events：issues、issue comments、pull request reviews、pull request review comments

建议让监听器只绑定 `127.0.0.1`，并通过反向代理只暴露 webhook 路径。Nginx 示例和更多运维细节见 `chore/autofix/DEPLOYMENT.md`。

## 运维

健康检查：

```bash
curl http://127.0.0.1:8765/health
```

跟随最新 Codex 任务日志：

```bash
python3 chore/autofix/tail_logs.py
```

重启服务：

```bash
sudo systemctl restart autofix.service
```

查看服务日志：

```bash
journalctl -u autofix.service -f
```

## 安全说明

不要提交 `chore/autofix/.env`、运行时日志、`.codex/` 或本地自动化状态。本仓库的 `.gitignore` 已配置为忽略这些文件。

webhook 会使用 `AUTOFIX_WEBHOOK_SECRET` 校验 `X-Hub-Signature-256`。请使用足够长的随机值，并在泄露后立即轮换。

## 许可证

MIT。见 `LICENSE`。
