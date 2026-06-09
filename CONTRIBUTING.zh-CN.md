# 贡献指南

感谢你为 Autofix 做贡献。请保持改动聚焦，修改前先理解自动化流程，并避免提交运行时状态。

## 开发准则

- 修改代码前先阅读 `AGENT.md`。
- 改变行为前先检查相关代码路径。
- 保持改动小而明确，只处理当前 issue 或改进点。
- 当安装、配置或 webhook 行为变化时，同步更新文档。
- 不要提交密钥、日志、生成的 Codex policy 文件、本地 agent 状态、缓存或虚拟环境。

## 本地检查

修改 Python 代码后，至少运行：

```bash
python3 -m py_compile chore/autofix/listener.py chore/autofix/tail_logs.py
```

修改安装或部署逻辑后，检查：

```bash
shellcheck chore/autofix/install.sh
```

如果当前环境没有 `shellcheck`，请在 pull request 中说明。

## 提交风格

使用英文 Conventional Commits：

```text
docs: add project setup guide
fix: handle malformed webhook payload
feat: resume codex jobs from pr feedback
```

提交信息需要足够具体，便于 reviewer 理解改动原因。

## Pull Request

Pull request 应包含：

- 改动摘要。
- 验证命令和结果。
- 任何运维影响，例如需要新增或修改的环境变量。
- 如适用，关联对应 issue。

不要包含 `chore/autofix/.env`、`chore/autofix/logs/` 下的文件、`.codex/`、`.agents/` 或生成的缓存文件。
