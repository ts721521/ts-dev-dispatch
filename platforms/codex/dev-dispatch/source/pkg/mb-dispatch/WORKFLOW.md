# dev-dispatch 项目工作流程

本文件是 dev-dispatch 内部工作说明，不是另一个技能入口。先运行 dev-dispatch/anyinit.py ensure，从其输出定位当前项目的工作目录；不得从模板目录直接派工。

巡检、独立审查、accept 收口和常见异常处置的完整操作手册见同目录 `PATROL-PLAYBOOK.md`。新 AI 应同时阅读该手册与项目 AGENTS.md/HANDOFF.md，不只看命令清单。

每次启动先遵循入口 SKILL.md 的模型核对步骤：运行 model_check.py，搜索并打开官方最新目录，与 Codex 可见目录及全局配置交叉核对；发现已验证的新型号先更新分配及生成脚本，再派单。记录日期、来源和变更，保留明确固定模型；不可用或无法核实时说明缺口，不能宣称已是最新。

读项目 AGENTS.md、最近交接记录和 Gitea 工单/评论，以仓库与工单的实际状态决定下一步。任何具备项目上下文的 AI 都能接续，不依赖某个主对话。

## 角色与模式

协调席负责澄清、拆分边界、派单、验收与合并；执行席负责有界实现；复杂席负责难题与根因；审查席从新会话独立核查实现及验证结果。简单修改不为凑角色额外派人。

A 分级、B 快速执行/强审查、C 全快速但可返工升级、D 固定单模型。
配置全局位于 Codex 目录的 dispatch.json 和 dispatch-mode.json，由脚本读取。D 的全部子任务和审查使用 single_model，禁止自动升级或通过 --model 偷换。主会话模型取决于 Codex 当前任务设置，脚本无法改变它；不把“子任务单模型”冒充“主会话也已切换”。
每次开始调度，先读 mode show，再执行 python codex_runtime.py role-prompt --role coordinator --mode <当前模式> 并遵循输出职责。执行/复杂任务/审查的职责由 spawn 从同一配置加入任务卡；空提示词使用内置职责，不取代项目 AGENTS.md 或任务边界。

模型分档基线（2026-10-19，后续每次启动重核）：Luna 处理明确的小任务，Sol 6.1（gpt-6.1-sol）承担日常开发，Astra 处理难题；不读取 .zcode，不调用 zcode.cjs，不使用 GLM 池轮换、峰时计费暂停或 ZCode 额度探测。D 缺省为 Sol 6.1，不继承主会话的旧模型。
T0=边界明确的机械小改，T1=普通开发，T2=跨模块或较高风险，T3=复杂根因/架构/底层问题；不要为了节省单次用量把困难工作错分到低档。A 按难度分级；B/C 执行默认 Luna，已知能力瓶颈可 --escalate，不必先返工多轮。D 保持指定模型，能力不够时报告证据，不偷偷换模。
普通审查使用 Sol 6.1/medium（B high、C Luna），T2 high，A/B 的 T3 使用 Astra/high。不默认 max/ultra，不把所有任务当架构评审。常规一次独立审查，修复后只复核发现及关联变化；升级后仍无进展则定位缺失证据或缩小任务，不循环重试。协调席配置只是当前主对话的推荐设置，不能冒充自动生效。

## 工作命令

在本项目脚本目录执行：

- python api.py board：读取看板；python api.py comments <issue>：读取进展。
- python spawn.py mode show / mode set tier|flash-all|flash-everything|single-model：全局模式。
- python codex_runtime.py config show / config set --single-model <模型>：全局模型。
- python config_ui.py：Codex 全局 A/B/C/D 推荐与个人方案、模型/思考强度/角色提示词编辑。保存只写方案库，应用才改变派单；重复打开复用本地服务。
- D 编辑区可统一设置四个派单角色的思考强度，也可逐个微调；主会话的模型与思考强度仍由 Codex 任务设置决定。提示词留空使用推荐职责，升级不覆盖自定义文本。
- python spawn.py <issue> --dry-run：检查项目、分支、角色、模型和 Codex 执行通道。
- python spawn.py <issue>：启动 Codex 执行席；--rework <反馈文件>：按记录的 Codex thread ID 续跑。
- python spawn.py <issue> --escalate：明确诊断能力不足后升级本次执行；D 不换模型。--thought auto 与不填写相同，支持显式 low/medium/high/xhigh/max。
- python spawn.py review <issue>：新会话审查；python spawn.py status <issue>：状态。
- python api.py accept <issue> <head> <title> <review正文>：按工具要求验收并合并。
- python patrol.py digest：按需检查进展。定时巡检只在用户要求无人值守时启用。

Codex 使用自己的 CLI 登录态，权限遵循其 workspace-write 设置。启动失败要返回具体原因，不得换成 ZCode、搬运供应商密钥或自动放宽权限。

## 开发与收口

派工给出目标、文件 ownership、验收和必要上下文。遇到不明底层先查项目知识与 s3d-knowledge-corpus 的相关条目；需要逆向时遵守项目授权范围，验证后的发现按知识库约定回写。不要无差别载入全部知识库。

**知识库强制（2026-10-26）**：写代码、审查和排障遇到底层机制、接口契约、字段语义、结构口径不明确时，先查知识库，禁止反复乱测试/盲改参数代替查证。顺序：项目 knowledge/ 按条目 grep → kb-access 三层通道（kb 语义/kb-sym 符号/kb-asm 关系与 IDL）→ 官方文档/反编译证据 → 受控实验。机制/契约/口径类审查断言必须指回知识锚或查询命中；通道故障如实登记后回落 grep；查无覆盖写明“已检索 N 处无覆盖”，不凭猜测定案。

验证与改动风险相称。工作树、构建结果、提交和审查反馈记录在工单中；失败保留可接续的真实状态，不能把 precheck 通过当成模型执行已成功。额度查看使用 Codex 自己的界面或工具，不展示 GLM 额度假数据。

合并前验证目标提交和必要结果，合并后确认 HEAD 可达目标分支、临时工作树干净/未锁定/无活跃任务且非主/当前工作树，使用 git worktree remove <exact-path>、git worktree prune 和 git branch -d <branch>。任一条件不满足则保留并报告原因。不使用强制删除或 git clean。
