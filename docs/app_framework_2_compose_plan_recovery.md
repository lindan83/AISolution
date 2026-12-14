# Compose plan 校验与修复格式恢复

本文件记录历史问题及当时的修复。响应格式现已收敛为固定协议 v1，以下“接受 files 或 sharedFiles”的做法已被替代：在线源码修复只接受 files，完整 plan 保留 sharedFiles/batches/assemblyFiles。详见 [固定协议说明](../app_framework_2/README.md#固定代码生成协议-v1)。

报错缓存目录：2a2ce973a4d8143b8fb81b7c7742386a42c7f864ff152f7b9f639a4784c1eea8。

原始 plan 的 Builder2MainBottomTabs 用原生 Compose Surface/Row 与 selectableGroup/selectable 实现页签，activeTab 驱动选中状态，onClick 调用真实 onSelectTab。它有 Role.Tab 语义和原生图标/文字，却被仅接受特定 NavigationBar 名称的校验拒绝。后续修复返回 {sharedFiles:[...]}，但 plan 文件补丁合并只读取 files，因而报“代码生成结果不是文件列表”。

修复：共享页签既可使用 Material3 NavigationBar，也可使用一个状态驱动、含 Role.Tab 与真实 onClick 回调的原生 Row 选择组；仍拒绝多个导航栏、固定选中状态、缺少回调或语义的实现。带参数和尾随 lambda 的 Kotlin 调用按实际调用位置去重，避免同一 NavigationBar 被嵌套 call_expression 节点计数两次。Plan 文件修复接受 files 或仅含 sharedFiles 的对象，保持原 batches/assemblyFiles 和其它共享文件，拒绝越界文件及元数据改写。重试提示明确 plan 源码补丁格式。

验证：327 项相关回归通过。原始 plan 与合并修复后的 plan 均通过主容器及完整计划校验，10 个共享文件和 8 个批次计划保留。原始缓存文件未改动；未调用模型重新生成，也未宣称完整 Compose APP 已通过编译/运行。

未改动流水线版本或初始 plan 提示输入。更新框架后，保持原参数和缓存目录，以 --use-cache true 重跑，可让恢复逻辑重新校验已保留的 plan 并继续后续阶段。
