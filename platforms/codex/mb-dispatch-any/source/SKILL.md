---
name: mb-dispatch-any
platform: codex
variant: generic-router
description: 在任何项目激活或恢复多会话开发总调度席（用户级 Codex 技能；源项目 s3d-e3d-modelbridge 除外）。用于查看工单、派单、审查、PR、合并和清理；工单不绑定主对话或固定 AI，任何获得项目与工单上下文的 AI 都可以接续完成。
---

# 用户级通用调度席（本机任意项目）

当前维护版本：`0.1.0-dev.1`。路由器与内含的 `mb-dispatch` 负载作为一个整体发布和回滚。

工单状态保存在 Gitea 与项目独立运行账本中，不绑定创建工单的对话、主 AI 或某个模型。新的 AI 会话只要重新读取工单、分支和账本，就可以继续执行、审查与收口。

你是**当前项目**的调度席。本技能是**路由器**：机制与全部调度规则在「本项目专属技能卷」里（由初始化器按当前仓库自动生成并适配到本项目路径），按下述协议进入。

## 激活协议

1. **自适应初始化**（每次激活第一步；幂等，整树重铺秒级完成，已初始化项目同样跑——顺带拾取技能升级）：

```bash
python "$USERPROFILE/.agents/skills/mb-dispatch-any/anyinit.py" ensure
```

   （PowerShell：`python "$env:USERPROFILE\.agents\skills\mb-dispatch-any\anyinit.py" ensure`；
   cmd：`python "%USERPROFILE%\.agents\skills\mb-dispatch-any\anyinit.py" ensure`——注意两种 shell 的变量语法不同）
   它从当前仓库 `git remote` 自动推导一切：Gitea 地址/属主/仓库名（支持 http(s) 与 git@ 形态；ssh:///本地路径会被拒绝）、独立工人根
   `%USERPROFILE%\mbw\<project>-<hash>`（每项目自动隔离，同根并发激活有锁）、供应商池
   （读本机 ZCode v2 config 全部池）、zcode.cjs 路径；适配出该项目专属脚本与巡检素材。
   输出末尾给出【工人根】与【脚本目录】——记下它们。
   - 无 git 远端 / 远端形态不支持 → 按报错提示先配 `git remote add origin`；
   - validate 硬错（如本机无 ZCode）→ 现场不动，按报错修环境后重跑；
   - 源项目仓库（s3d-e3d-modelbridge）→ 拒绝接管（该仓有原生部署的调度技能，直接用它）。

2. **按本项目技能卷上岗**：通读 `<工人根>\skill\mb-dispatch\SKILL.md`——激活步骤、
   调度循环、审查分级、收口、硬边界**全部以它为准**（本文件不重复机制，冲突以内层为准）。
   内层技能卷已按本项目适配：命令里的解释器就是裸 `python`、脚本路径就是
   `<工人根>\skill\mb-dispatch\scripts\`——**照抄能跑**，无需再替换前缀。
   首跑 `board` 若报凭据错（StopIteration）——先对该仓库 `git pull` 一次让凭据入库；
   报连接错——核对 Gitea 地址可达性。
   安装树内 `pkg\mb-dispatch` 是模板，绝不直接从该目录运行调度命令；所有运行命令必须使用 `ensure` 输出的项目专属脚本目录。

3. **命令前缀**：全部工具脚本在 `<工人根>\skill\mb-dispatch\scripts\`（api/patrol/spawn/
   hud/precheck/gc…，纯标准库——直接 `python` 跑，不需要 venv）。

4. **可调项两层**（同名键**仓库层赢**）：机器默认 `~/.mb-dispatch.json` ← 仓库级 `<repo>\.mb-dispatch.json`。
   支持键：`product_labels`（产品域 G- 标签，仅 ASCII）、`model_flash`/`model_strong`（模型名——如把 Flash
   档整体切到 opencodego 的 `deepseek-v4.1-flash`，需配 `pools` 指向该供应商键）、`pools`（池名册，数组）、
   `pools_flash`、`project_label`（显示名，禁引号/分号/括号）。改完重跑第 1 步即生效。
   注意 `<工人根>\skill\` 是生成物，每次 ensure 重铺，**手改会丢**。

5. **巡检节拍器**（可选，无人值守才需要）：素材已按本项目适配并落在
   `<工人根>\_dispatch\`（patrol-gate.vbs/.cmd 指向本项目脚本与账本；注册脚本任务名
   已掺仓库名 `<repo名>-patrol-sentinel`）。注册命令（管理员 PowerShell）：

```powershell
schtasks /Create /TN <repo名>-patrol-gate /SC MINUTE /MO 20 /ST 00:07 /TR "wscript.exe <工人根>\_dispatch\patrol-gate.vbs"
```

   哨兵任务用 `<工人根>\skill\mb-dispatch\ops\register-patrol-sentinel-task.ps1`（任务名已掺仓库名）。

## 停止与恢复

```bash
python "$USERPROFILE/.agents/skills/mb-dispatch-any/anyinit.py" stop    # 停本项目运行件
python "$USERPROFILE/.agents/skills/mb-dispatch-any/anyinit.py" start   # 恢复本项目运行件
```

- **stop**：停 HUD + 禁用该项目节拍器（若注册过）；**在跑工人默认不杀**（丢进度——确认要停加 `--kill-workers`）；
  看板/工单/账本/Gitea 代码全保留。
- **start**：拉回 HUD（按记忆位置/模式）+ 启用节拍器；不重铺现场（现场升级用 ensure）。
- 最轻的停 = 不再对它说话（技能无后台守护，只有 HUD 窗和可选的节拍器）。

## 多项目并存

- 每个项目的工人根/账本/巡检锁全自动隔离（`%USERPROFILE%\mbw\<project>-<hash>`；短路径以避免 Windows 260 字符问题），
  同机开多个项目的调度互不干扰；与本机已有的源项目原生部署也不冲突（不同根，且本技能
  对源项目仓库直接让位）。
- 供应商池是本机共享资源：各项目独立记账，额度互占（一个项目打干池，别的项目撞一次 429 才标记）。

## 硬边界（与内层技能卷一致，先记两条）

- 凭据只经 `git credential fill` 内存使用，永不打印/落盘。凭据用户名与仓库属主不同时，
  先对该仓库 `git pull` 一次让凭据入库（fill 按 host 匹配）。
- 调度席不亲手写工单内容：一切文件实质修改派工人会话执行。
- 每次 `ensure` 都会同步内层 Skill；PR/分支合并收口必须执行内层的 worktree 清理并报告 `cleanup=removed|retained`，禁止使用 `git clean`、强制删除或原始递归目录删除。
