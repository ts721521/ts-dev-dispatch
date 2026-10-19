# 保密规范（强制）

本仓库属于个人/团队内部资产。**任何密码、口令、Token、私钥、恢复码、API Key 均不得进入本仓库。**

## 禁止

- 禁止提交 `.env`、`.env.*`（`.env.example` 除外）、`*.pem`、`*.key`、`*.pfx`、`*.p12`、`id_rsa*`、`id_ed25519*`、`credentials*`、`secrets*`、`.git-credentials`、`.netrc`
- 禁止在源码、配置、注释、测试用例、文档、提交信息中写入真实凭据
- 禁止在日志、截图、示例输出中保留真实凭据
- 禁止把凭据通过 AI 对话、聊天、邮件、共享目录传播

## 必须

- 凭据通过环境变量、系统密钥环（libsecret / gnome-keyring / DPAPI）、或受控的 600 权限文件注入，并在运行时读取
- 配置模板使用 `.env.example` 并写占位符（如 `YOUR_TOKEN_HERE`），不得填真实值
- 提交前自查：`git diff --cached | grep -iE 'password|token|secret|api[_-]?key|BEGIN .*PRIVATE KEY'`
- 若发现已泄露：立即停止推送，轮换该凭据，清理历史（`git filter-repo`），并通知所有协作者

## 协作 AI 附加要求

接入本仓库的任何 AI 助手（Codex / Claude / Gemini / GLM / OpenCode 等）：

- **不得** 读取、输出、复述、摘要任何凭据值；只能报告元数据（是否存在、路径、权限、账号名、公钥指纹）
- **不得** 使用 `cat`/`grep`/`strings`/`printenv`/`secret-tool --all` 等方式查看凭据文件或密钥环
- 需要用户输入密码时，一律弹窗本地输入，不经 AI、不进对话
- 发现泄露立即告知用户渠道与范围（不复述值）并协助轮换

## 本地网络说明

本仓库承载于内网 Gitea（`192.168.3.2:8418`），仅局域网可达，但这**不构成**允许明文存储凭据的理由：内网设备被攻破、笔记本丢失、备份外泄、AI 对话记录都会导致凭据泄露。
