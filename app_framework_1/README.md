# app_framework_1

入口：app_builder.py。包含 19 个业务 Python 文件，以及包初始化文件。

从项目根目录运行：

```bash
python -m app_framework_1.app_builder --help
```

也可直接运行 `app_framework_1/app_builder.py`。函数调用使用 `from app_framework_1 import app_builder`。

所有项目内导入使用本包的相对导入，模板也位于本目录。修改当前目录中的模块不会改变其他目录的副本。第三方 Python 包仍由运行环境提供。

输出、设计稿、模型配置等参数保留原语义，默认相对路径仍相对于运行工作目录。

`module_manifest.json` 记录模块清单；模板直接从本目录的 `template/` 读取，随整个框架目录一起打包，无需生成或解压 `template.zip`。后续维护直接修改本目录，不再从根目录同步源码。


## 导航、编译和修复资源

页面通过 typed callback 与导航宿主通信；具体导航实现和对应固定版本依赖由 AI 根据技术提示词生成。AI_BINDING_HINTS 和 UI 绑定契约继续用于输出集成报告，业务请求和接线由集成脚本处理。

默认修复 skill 位于 `skills/ui-build-repair/SKILL.md`，从本目录读取，不受共享 BUILD_REPAIR_SKILL_DIR/URL 环境变量影响，不再下载远程 skill。`--repair-skill-url` 已停用；显式本地 `--repair-skill-dir` 可用于受控覆盖。部署时应打包整个 app_framework_1，包含 Python 模块、template、skills 及其文件；单独部署旧 Python 下载列表不能满足新资源要求。

在项目根目录执行 `python compress_zip.py app_framework_1`，生成 `app_framework_1.zip`。ZIP 不包含外层 `app_framework_1/`，顶层为 Python 文件，资源仍保留 `template/`、`skills/` 的目录结构。压缩脚本自动排除 Python 缓存、Git 元数据及自身输出文件。

将此 ZIP 手动上传到 APP GLUE 配置的 `AI_PY_LIB_URL` 下。dev/prod GLUE 下载一次框架 ZIP，验证后将内容解压到 GLUE 所在目录，通过该目录注册包路径并加载顶层 `app_builder.py`。不再分别下载框架 Python 文件或 template.zip；base_lib 的环境初始化仍沿用现有方式。APP GLUE 启用编译检查，编译失败不会提交完成回执。

构建进程使用环境变量中的 `JAVA_HOME` 和 `ANDROID_HOME`（或 `ANDROID_SDK_ROOT`）。Flutter 在同一套 Android 工具链上打包 APK，并优先使用 `FLUTTER_HOME`。生成工程时，已设置 `JAVA_HOME` 的环境使用该 JDK 来启动 Gradle Daemon。

编译失败会保留工程和 build_verification_report.json 并抛出异常，不会上传。显式跳过编译会返回 success=false、buildStatus=not_requested，且不上传；CLI 以失败退出码表示未完成编译验收。编译通过后才尝试上传，返回 success=true、buildStatus=passed，并以 uploadStatus 独立报告上传结果。

INTERNET 是必须保留的基本应用权限，Android/Compose 共用模板和 Flutter 主清单模板均保留该声明，Android View 清单生成器也会添加。生成代码写入后，脚本会补齐遗漏的权限，避免 AI 覆盖模板时丢失。生成提示词和修复 skill 要求保留此权限；具体业务/API 请求仍由集成脚本处理。

截图压缩缓存位于系统临时目录的 ai-gen-code/app_framework_1/images，按源图片内容和压缩参数区分，更新原图不会复用旧压缩图。

AI 返回的 `strings_gen.xml` 与脚本提取的文案按资源名合并，保留已有资源及格式属性；同名不同内容会明确报错。资源名与原有声明冲突时，脚本为新文案选择其他名称。资源化后再次去重应用 R 导入；资源检查报告同时列出未定义的字符串引用。

最终上传 ZIP 使用本目录的 `package_app_source_artifact`，按 app_framework_2 的源码打包规则排除 build、Gradle/Kotlin/Flutter/原生构建缓存及 APK/AAB/DEX/class 等构建产物，保留源码、资源、Gradle wrapper JAR、项目依赖和绑定报告。ZIP 保留 appid 根目录结构，归档内的产物清单按实际打包文件重新计算哈希；磁盘上的工程及 APK 不受打包影响。

每次生成都会保存 `code_generation_output.json`，不依赖 `--use-cache`，便于追查和恢复后处理前的 AI 输出。OpenHands 的完整脱敏 `agent.log` 不会被超时摘要覆盖；状态、超时信息和日志路径进入修复历史。超时前留下的修改仍需通过候选和实际工程的编译校验；超时无代码变化、重复执行失败或连续补丁未改善诊断时会停止无效重试。GLUE 平铺解压后的修复子进程也会注册本目录的包路径。

并发代码生成会先校验 AI 的文件归属规划，再提交页面批次。页面入口路径必须与本批次文件路径一致；仅在整个规划中能唯一确认归属时，将文件名简写规范化为完整相对路径。真正的跨批次或共享文件归属错误会反馈给 AI 重做完整规划，最多两次规划请求。`codegen_plan_report.json` 保存原始规划、具体校验错误、路径规范化记录及通过校验的规划；两次都失败时保留报告并明确终止，不提交页面批次。

OpenHands 修复子进程发现缺少 SDK/tools 时，会用该子进程的 `sys.executable -m pip install openhands-sdk openhands-tools` 自动安装，安装后重新验证导入。已有可用依赖不会重复安装或主动升级。Linux/macOS 按解释器路径加安装锁，避免多个任务同时安装；pip 安装最多等待 180 秒，整个过程仍受修复子进程超时限制。安装失败、安装后仍无法导入或已安装 SDK 接口不兼容时，将明确返回 `agent_unavailable` 并停止修复重试。`agent.log` 保留安装诊断，报告记录解释器路径和脱敏后的失败原因。线上 Python 必须具备 pip、安装权限及可用的包下载源。

错误诊断同时写入文件和任务日志，统一复用本目录的 `log_utils.py`。任务日志包含生成/校验异常堆栈、环境缺失项、完整编译失败输出、OpenHands 子进程日志、pip 安装输出及补丁拒绝原因。完整诊断文件按块输出，不因报告摘要截断而丢失早期错误；日志统一对环境凭据和含用户名/密码的下载源 URL 脱敏。每个错误仍保持原有失败或重试语义。


编译修复权限已放开到整个生成项目：OpenHands 可以修改、创建、重命名或删除项目内任何文件，包括 root/settings/wrapper、Manifest、资源、属性文件和绑定报告。脚本不再按文件类型、已有文件、固定版本、SDK 设置或旧符号/文案限制补丁；仅限制路径在项目内，并保留候选工程与原工程的独立编译验收。修复阶段可以按实际需要修改 Manifest，并应保留基本 INTERNET 权限。构建缓存和生成输出由构建重建，不作为需要重放的项目输入。


## 工程模板版本

工程模板的稳定版本基线（2026-11-20）：Android、Compose、Flutter Android 均使用 AGP 9.5.1、Gradle 9.9.2、Kotlin 2.4.21；Compose BOM 为 2026.11.01。Gradle 运行环境使用 JDK 21，应用 Java/Kotlin 字节码目标为 JVM 17。AGP 9 使用内置 Kotlin，根构建脚本按官方方式声明新版 KGP runtime，页面模块不再应用 `kotlin-android`；Flutter 使用 `ApplicationExtension` 和 `compilerOptions`。Android/Compose 的 compileSdk 为 37.1、targetSdk 为 36；Android View minSdk 为 23，Compose minSdk 为 24（新版 Material 3 要求）。Flutter 的 SDK 版本由 Flutter SDK 提供。

六套模板的 Wrapper JAR 和 Unix/Windows 脚本同步为 Gradle 9.9.2，分发 ZIP 固定 SHA-256 校验。版本依据：[AGP 官方发布说明](https://developer.android.com/build/releases/agp-9-5-0-release-notes)、[Gradle 官方稳定版信息](https://services.gradle.org/versions/current)、[内置 Kotlin 升级方式](https://developer.android.com/build/releases/agp-9-0-0-release-notes#upgrade-to-a-higher-kgp-version)。后续新建工程使用此基线。

## 截图生成的独立辅助模块

本目录不再包含 app_builder2.py、builder2_utils.py 或两个集成入口的副本。截图入口仅引用本目录的 job_scheduler.py（串行和并发请求）、ui_codegen_contracts.py（页面状态/入口签名校验）、ui_binding_report.py（绑定报告），不导入 HTML builder 或集成脚本。绑定报告 JSON 格式保持兼容。


调度统一位于 job_scheduler.py：串行 Scheduler 使用一个 worker，并发 ParallelRequestScheduler 使用配置的多个 worker；两者共享限流、重试、超时和 close 逻辑。MultiWorkerScheduler、TokenBucket 和 request_scheduler.py 已移除。
