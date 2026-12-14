# app_builder.py 截图生成流水线

默认使用 3 个请求工作线程，所有请求与传输重试共享 QPS 限制（默认 0.5）。UI 分析按页面并发，同一页面的全部状态保持在同一个请求中。JSON 解析重试与传输重试分开；请求失败或超时不会重复进入解析重试。

代码生成默认 `--codegen-mode auto`：页面数大于 `--codegen-batch-size`（默认 2）时分批生成。先规划共享源码、页面入口签名和文件归属，再并发生成页面批次，最后按实际签名组装入口。批次不能覆盖其他批次或共享文件；任一批次失败时不运行组装。`--codegen-mode batched --codegen-batch-size 1` 可让每个页面成为独立批次。

`--execution-mode serial --codegen-mode single` 使用串行请求和整包代码生成。并发与代码批次还可通过 `--llm-workers`、`--llm-qps`、`--llm-max-attempts`、`--llm-timeout-seconds` 配置；函数 `create()` 提供对应参数。

Android 生成源码的应用 R 引用统一使用 `namespace.R`；`applicationId` 仅用于应用标识。系统和第三方库的 R 引用保持原样。

Compose 的导航实现、AppNavHost()、MainActivity 和完整 app/build.gradle.kts 均由 AI 根据技术提示词生成；需要调整版本目录时，同时生成完整 gradle/libs.versions.toml。提示词提供移除固定 Navigation 2 依赖后的基础 Gradle 配置，AI 为所选 API 配置依赖和插件，脚本不维护导航版本分支或固定版本表。脚本只验证入口和构建文件完整性、namespace/applicationId，并写入允许的构建文件位置；缺少产物会重试生成，不再兜底写入固定导航图或 Activity。公共模板保持原样。代码缓存包含这些构建文件，新流水线指纹使旧缓存失效。

默认生成后检查编译，并通过已有的共享 OpenHands 修复循环处理失败。`--repair-agent-backend none` 可关闭代理修复，`--try-build false` 可跳过构建；检查与修复结果写入 `build_verification_report.json`。这里接入的是已有修复机制，运行时仍需其 OpenHands 环境和模型配置。

app_builder.py 的 Compose 产物使用专用修复策略：根据真实编译诊断允许纠正固定依赖、插件和版本目录版本，并添加必要的固定版本编译插件；保留已有依赖/插件标识、Android 配置和源码行为检查。此策略不作用于 app_builder2.py 或其他入口。

本次逻辑仅由 app_builder.py 和 app_builder_utils.py 启用。app_builder2.py、builder2_utils.py、公共调度器、公共生成模块及模板均未修改。
