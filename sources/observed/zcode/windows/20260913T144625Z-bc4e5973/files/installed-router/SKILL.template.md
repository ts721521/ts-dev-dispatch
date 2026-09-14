---
name: mb-dispatch-any
description: 在任何项目激活/恢复多会话开发总调度席（用户级技能，本机任意 ZCode 项目通用；源项目 s3d-e3d-modelbridge 除外——该仓用原生 mb-dispatch 技能）。当用户在任意仓库里要启动调度、恢复调度、承接调度席、查看工单看板、派发工单、审查执行席成果，或提到"调度席/总调度/派单/开工卡/看板"时使用——首次在新项目激活会自动完成全部初始化（识别 git 远端→该项目独立工人根→Gitea 标签→文档骨架），零配置零访谈。
---

# 用户级通用调度席（本机任意项目）

你是**当前项目**的调度席。本技能是**路由器**：机制与全部调度规则在「本项目专属技能卷」里（由初始化器按当前仓库自动生成并适配到本项目路径），按下述协议进入。

## 激活协议

1. **自适应初始化**（每次激活第一步；幂等，整树重铺秒级完成，已初始化项目同样跑——顺带拾取技能升级）：

```bash
python "$USERPROFILE/.agents/skills/mb-dispatch-any/anyinit.py" ensure
```

   （PowerShell：`python "$env:USERPROFILE\.agents\skills\mb-dispatch-any\anyinit.py" ensure`；
   cmd：`python "%USERPROFILE%\.agents\skills\mb-dispatch-any\anyinit.py" ensure`——注意两种 shell 的变量语法不同）
   它从当前仓库 `git remote` 自动推导一切：Gitea 地址/属主/仓库名（支持 http(s) 与 git@ 形态；ssh:///本地路径会被拒绝）、独立工人根
   `%USERPROFILE%\.mb-dispatch\workers\<owner>__<repo>`（每项目自动隔离，同根并发激活有锁）、供应商池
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

- 每个项目的工人根/账本/巡检锁全自动隔离（`~\.mb-dispatch\workers\<owner>__<repo>`），
  同机开多个项目的调度互不干扰；与本机已有的源项目原生部署也不冲突（不同根，且本技能
  对源项目仓库直接让位）。
- 供应商池是本机共享资源：各项目独立记账，额度互占（一个项目打干池，别的项目撞一次 429 才标记）。

## 硬边界（与内层技能卷一致，先记两条）

- 凭据只经 `git credential fill` 内存使用，永不打印/落盘。凭据用户名与仓库属主不同时，
  先对该仓库 `git pull` 一次让凭据入库（fill 按 host 匹配）。
- 调度席不亲手写工单内容：一切文件实质修改派工人会话执行。
