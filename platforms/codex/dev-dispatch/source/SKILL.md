---
name: ts-dev-dispatch
description: 在 Codex 中为当前 Git 项目接续工单、派单、独立审查、合并和清理。通用开发调度，使用 Codex 模型，支持包括 ModelBridge 在内的项目。
metadata:
  platform: codex
  version: 0.1.0-dev.27
---

# TS-dev-dispatch 通用开发调度

本技能只启动 Codex，模型和登录态由 Codex 提供。不得读取 ZCode 配置、调用 ZCode CLI 或把供应商池作为 Codex 的模型来源。

## 安装与本次更新（0.1.0-dev.27）

归档流式落盘；`MB_ARCHIVE_TIMEOUT` 默认 1800 秒。仅裁剪未改动的
`experiments/*/output/asm/*.json`，任一改动或 merge-base 不可确定均全量回落；
预检报告列出排除路径、回落、实际字节及耗时。审查 diff 与历史 Git 对象保持完整。
发布包从指定提交 blob 生成，并逐字节校验；工作树 CRLF 或未提交内容不进入包。

本版 #1511：新派 Codex 执行席每 300 秒检查 PID/startedAt；无本代回执的死亡席位
按原提示词和 sessionId 自动恢复一次，仍退出则贴卡升级协调人。恢复额度不随手动
重派清零。进程状态未知、评论 API 失败时保留等待，不据此重复派单。
E2 优先报告 base_ref/diff_rng 或匹配指纹的 spawn 冻结区间，右端始终复算当前受审头。
全量预检共用 `~/.codex/_dispatch/gate4c.lock`（不随 TEMP/CODEX_HOME 分裂），
最长等锁 1800 秒并输出 wait。死亡内核锁立即释放；活席超过 30 分钟不强拆。
Windows 门禁用 kill-on-close Job Object 保护子进程树；POSIX 保持文件锁互斥，
尚未认证父进程被杀时的后代清理。登记/发布不替换现场安装，不给已在跑的旧席位补挂监视。


其他 AI 的安装、升级、回滚和隔离验证见维护仓 `docs/CODEX-INSTALL.md`；不要直接把本源码目录当已安装技能使用。安装后先运行 `anyinit.py ensure` 生成项目现场，再按现场 `pkg/mb-dispatch/WORKFLOW.md` 执行；巡检与收口的完整操作手册见 `pkg/mb-dispatch/PATROL-PLAYBOOK.md`。

dev.26 修正：巡检手册 PATROL-PLAYBOOK.md 正文同步活模板 v4.2–v4.6 增补（审查席 astra+high、
峰时守卫、补席打标、T3 存在性查、Gitea 坑、临时根裁决），并新增 §15 活模板内容摘要——
交接不再只有模板路径而无内容。

dev.25 修正：打包自检的 #982 真人本第二符号按 Codex 通用线 patrol 在场符号
（snapshot_ledgers）移植，包内 `precheck.py --self-test` 全绿；dev.24 合入时随附
Gitea 28.2.0 API 复核、ruff 时代规则钉与无 tomllib 解释器 fail-closed 三项配套。

本版同步了当前生产使用的门禁与审查规则：全历史 Git mirror 供预检溯源测试、accept 证据包指纹绑定、合流/锚点检查、异常收尾和回退、patrol 工作流快照核验，以及**知识库强制查询**——写代码和审查遇到底层机制、接口契约、字段语义或结构口径不明确时，先查项目 knowledge/ 与 kb-access 三层通道（kb/kb-sym/kb-asm），再查官方文档或反编译证据，最后才允许受控实验；禁止反复乱试代替查证。项目没有覆盖时必须声明检索范围，不能猜测定案。

## 每次启动先核对模型（先于初始化和派单）

每次调用本技能，先运行 `python <本技能目录>/model_check.py`，读取当前 Codex 模型目录时间、可见型号、全局配置与待核对项。初始化器 ensure 也会输出同一检查；本地缓存只证明目录曾列出型号，不能证明它是全球最新或本次请求一定可用。
随后搜索并实际打开 [OpenAI 当前模型目录](https://developers.openai.com/api/docs/models) 和 [当前模型指南](https://developers.openai.com/api/docs/guides/latest-model)，核对是否出现更适合快速、标准、复杂/审查档的新型号，再与当前 Codex 可见目录交叉检查；不能把本文的型号表、旧会话或 API 发布信息直接当成 Codex 账号可用性。
发现经过核实的后继型号时，在本次新派单前更新运行时支持列表、推荐默认值、入口及 WORKFLOW，再用 config set 更新受影响的全局档位；保留用户选定的模式、思考强度、自定义角色提示词与明确固定的模型。不要按型号字符串排序推断能力，也不要把所有档位替换成同一个最新型号。更新后验证四种模式路由和升级路径，再重新 ensure 同步生成脚本。个人方案保留原值，选择旧方案时重新说明差异。
记录核对日期、官方来源、本机目录时间、旧→新分配与保留原因；没有更新也明确说明本次已核对。断网、缓存过期或目录缺失时不得宣称“已是最新”；说明缺口，只能沿用已验证可用的配置，不猜型号、不自动降级。未知型号需核实后加入支持列表，禁止直接绕过校验。

当前核对基线（2026-10-19）：快速 `gpt-6-luna`，标准/协调/普通审查 `gpt-6.1-sol`，复杂任务与 T3 审查 `gpt-6-astra`；旧 `gpt-6-sol` 仅保留为显式兼容选项。以下表中的 Sol 均指本次核实的 Sol 6.1，不是永久型号承诺。

在目标仓库运行本技能目录内的初始化器：
python <本技能目录>/anyinit.py ensure

读取输出的项目名、仓库路径和脚本目录，再读取 <工人根>/skill/mb-dispatch/WORKFLOW.md。内部工作说明不是第二个技能入口，模板目录不是可执行的项目现场。
本机唯一公开安装入口为 `~/.agents/skills/ts-dev-dispatch`；`dev-dispatch` 是旧安装名，升级时移出技能发现目录。源码仍维护在 `platforms/codex/dev-dispatch/source`，内部 `pkg/mb-dispatch` 不是公开技能名。

工人根为 ~/mcw/<project>-<hash>，与其他平台隔离。已有现场和未完成分支保持原样；首次切换平台先核查 Gitea 工单和已有分支，避免重复派工。

模型配置：~/.codex/dispatch.json。
模式配置：~/.codex/dispatch-mode.json。
个人方案库：~/.codex/dispatch-presets.json。
设置了 CODEX_HOME 时使用该目录。两份配置全局生效，不读取仓库内的模型或模式覆盖，不改变已启动的任务。

| 模式 | 执行 | 协调/审查 | 返工升级 |
|---|---|---|---|
| A tier | T0 Luna/low；T1 Sol/medium；T2 Sol/high；T3 Astra/high | 协调 Sol/medium；普通审查 Sol/medium，T2 high，T3 Astra/high | 能力瓶颈才升级 |
| B flash-all | Luna，T0 low、其余 medium | 协调 Sol/medium；审查 Sol/high，T3 Astra/high | 可升级 Sol/Astra |
| C flash-everything | Luna，T0 low、其余 medium | 协调 Luna/medium；审查 Luna/medium，T2/T3 high | 可升级 Sol/Astra，明确记录 |
| D single-model | 选定 GPT-6 模型，默认 Sol 6.1 | 同一模型、按角色和难度分配思考强度 | 不自动换模型 |

这里的 flash 是旧模式标识，应称“快速模型”，不意味着 DeepSeek/GLM。
表中是本次核实的分档；完整标识是 gpt-6-luna / gpt-6.1-sol / gpt-6-astra。A 是缺省推荐，保留用户已有模式选择。普通任务不自动用 max/ultra；xhigh/max 仅显式选择，不以拉满思考替代能力分级。
单模型仍保留协调、执行、复杂任务和独立审查角色。审查使用新会话，不复用编写者上下文。
主会话模型和思考强度由 Codex 当前任务设置决定；脚本不能改变已运行的主会话设置。若 D 模式配置与主会话不同，应如实提示此差异。

从输出的项目脚本目录使用：

- python spawn.py mode show 或 python spawn.py mode set single-model
- python codex_runtime.py config show
- python codex_runtime.py config set --fast-model gpt-6-luna --standard-model gpt-6.1-sol --strong-model gpt-6-astra --single-model gpt-6.1-sol
- python codex_runtime.py config set --mode tier --role reviewer --model auto --reasoning high
- python config_ui.py：打开 Codex 全局方案界面；重复打开复用服务。选择 A/B/C/D 推荐或个人方案后点击“应用”才用于后续派单。编辑区默认折叠，支持命名、复制、删除方案及角色提示词；“保存”只写方案库，不激活。还原推荐/载入出厂默认先进入草稿，替换完整模型与角色配置，保留个人方案库。
- 每次开始新调度，先用 python spawn.py mode show 读取当前模式，再用 python codex_runtime.py role-prompt --role coordinator --mode <当前模式> 读取并遵循协调角色职责；项目 AGENTS.md 和用户任务边界仍然有效。worker/complex/reviewer 的提示词由 spawn 自动加入任务卡，无需人工复制。

无需为改模型重新生成项目技能。D 缺省固定 GPT-6.1 Sol，不继承主对话可能仍在使用的旧模型。旧 GPT-5.6 Luna/Sol/Terra、GPT-5.5 配置读取时明确提示对应 GPT-6 映射，保存后落盘；其他不支持的模型报错，不回退到旧模型或另一个平台。
每个模式可调整 coordinator/worker/complex/reviewer 的模型和思考强度；auto 使用表中分级。T3 执行项使用 complex 配置，其他执行项用 worker；审查按被审工单难度路由。D 的角色只能改思考强度，模型由 single_model 统一指定。
D 模式编辑区可一次设置四个派单角色的统一思考强度，或选择“按角色 / 难度推荐”；单独微调后显示“各角色分别设置”。这复用四个角色现有配置，不改变主会话，也不覆盖自定义提示词。提示词留空使用内置推荐职责；升级保留已有自定义文本。
先看任务边界和风险：清晰的小修改直接做，不为凑角色拆出多 Agent；复杂任务直接选 T3，无需先让小模型失败。普通改动一次独立审查，返工只复核修改和受影响部分。已证明能力不足可加 --escalate；网络、Git、配置失败先解决对应问题，不触发模型升级。升级一次仍无实质进展时重新定位缺失证据或重新拆分任务，不循环盲试。
项目元信息（例如 product_labels/project_label）可放在 ~/.codex/dispatch/site.json 或仓库 .codex-dispatch.json，它们不能覆盖全局模型选择。

工单不绑定主对话或某个 AI。新会话先读取 Gitea 工单、评论、分支和项目账本后再接续。收口只清理已验证合并、干净、无活跃任务的临时工作树，使用 git worktree remove 和 git branch -d，不强删。

所有项目均使用上述入口，包括 s3d-e3d-modelbridge。项目知识库、构建、真机验收等特殊要求读取项目 AGENTS.md 和相关文档，不把项目专属规则复制成通用限制。

mb-dispatch 名称留给 ModelBridge 原有项目专属技能；dev-dispatch 不调用或覆盖它，也不导入它的模型、运行状态或巡检任务。已有专属任务仍按原状态接续，新派工前核对工单和分支，避免重复执行。旧 mb-dispatch-any 已由本入口接替。
