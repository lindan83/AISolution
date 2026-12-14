# app_modules_integration_2

Compose 接线使用 Kotlin 语法树校验源码契约。在集成任务使用的 Python 环境运行 `python -m pip install -r app_modules_integration_2/requirements-kotlin.txt` 安装解析依赖。包内解析规则与框架 2 同步，两者可独立部署。

本包处理 `app_framework_2` 的 APP 生成产物。入口为 `app_binding_assistant.py` 和 `app_binding_code_generator.py`。全部项目内导入使用本包的相对导入。

```bash
python -m app_modules_integration_2.app_binding_assistant --help
python -m app_modules_integration_2.app_binding_code_generator --help
```

也可直接运行入口文件。包目录与 GLUE 解压到同级 `app_modules_integration_2/` 的部署目录均支持独立运行及修复子进程导入。

本包的静态资源已经独立保存：

- `skills/build-compile-repair/SKILL.md`：编译修复 skill，复制自原部署 ZIP，保留原修复权限。
- `resources/shared_business_binding_rules.json` 保存项目维护的贷款业务共用规则。规则用触发类型、页面关系和交互描述匹配产品动作，`actionKey` 标识项目内部规则。
- `resources/country_config.json` 提供国家区号兜底。绑定分析和编码都先使用交付清单中的有效区号，再以 `appid` 的最长国家后缀读取 `calling_code`。无法匹配国家或读取有效区号时直接中止。

资源路径基于模块的 `__file__`，不依赖当前工作目录。编译修复默认从包内 skill 创建本地快照，不下载远程 skill，也不读取共享 `BUILD_REPAIR_SKILL_DIR/URL` 环境变量。`--repair-skill-url` 已禁用；显式 `--repair-skill-dir` 必须位于包目录内。`--requirements` 可选，仅接受 APP 特定的结构化 JSON。省略时直接使用框架交付清单和包内共用规则。

`integration_contracts.py` 保存绑定契约及接线辅助逻辑。契约修复的提示词已内嵌在 Python 模块中，临时 JSON、skill 和缓存均由本次任务生成。集成针对已有应用工程。

Android Views 的 `Builder2Business` 由 `native_business_ports.py` 生成。脚本只在生成时使用 `originUri` 查找接口，生成代码使用 SDK 清单中的不透明 `id` 分发，包括 OTP 注册及资料刷新分支。`protocol_literals.py` 将模板和 Protobuf 原始字段映射中的字符串转换为数值序列，在运行时恢复原值；Java String switch 同步转换为等值判断，Kotlin 挂起操作中的相关私有变量也使用不透明名称。生成前和编译修复后执行字符串校验，并校验源码 SHA-256，明文重新进入适配器会导致集成失败。这些约束由脚本执行，不依赖 AI 读取本说明。旧 SDK 若在类型名中保留原始接口名称，需要先重新生成 SDK。

该处理避免原始路径和字段映射作为静态字符串进入适配器，不改变服务端协议。它属于静态混淆，运行时解码值仍可通过动态分析恢复。最终 APK 中同名的 UI 属性 getter（例如验证码输入契约的 `getSmsCode`）应按所属类判断，不能直接当作接口路径泄露。

Flutter 的新业务端口和旧根端口分别使用 `flutter_business_provider.dart.txt`、`flutter_root_api_bindings.dart`。`flutter_root_bindings.py` 按 SDK API ID 分发，从 Protobuf 源码提取字段映射，移除对 SDK 原始字段日志映射的依赖。`flutter_protocol_literals.py` 保护 Dart 字段字符串，Kotlin MethodChannel 桥接采用同一 JVM 字符串保护。通用 Dart coordinator 也使用 API ID、SDK 字段名称及受保护的映射值。编译修复后校验适配器源码和保护摘要。

Flutter Debug 的 kernel 会嵌入 Dart 源码，包括注释。因此集成完成字段提取后，会从复制进工程的 SDK Dart 文件中移除注释，记录修改前后的 SHA-256，并在编译修复后检查 SDK 源码是否重新包含原始路径。生成器使用的 SDK 清单和原始开发文档保留在工程运行时目录之外；源码 SDK 原件不受影响。

从项目根目录执行：

```bash
python compress_zip.py app_modules_integration_2
```

生成 `app_modules_integration_2.zip`，ZIP 顶层为 Python 模块及 module_manifest.json，保留内部 `skills/`、`resources/` 目录，不包含外层 app_modules_integration_2/，也不需要内嵌 skill ZIP。将 ZIP 上传到 GLUE 使用的 `build_tool/tool/ai_solution/app_modules_integration_2.zip`。

dev/prod 集成 GLUE 一次下载该 ZIP，校验模块、资源清单及 SHA-256，暂存校验通过后安装到 GLUE 脚本旁的 `app_modules_integration_2/`，并从该目录加载包。修改模块或静态资源后应同步更新 `module_manifest.json` 再打包。

Python 第三方依赖及 Android/Flutter/OpenHands 工具链由运行环境提供。任务输入包括 APP 产物、可选的 API SDK 和 RC 产物，以及可选的 APP 专用 JSON。

默认集成本地输出为 `outputs/integration_2/<appid>/`。 集成 2 的 GitLab 归档路径以 `integration_2/` 开头。

Android 的 `api_sdk_dependencies.json` 在编译验证和修复期间保留于工程目录。最终构建成功后，集成脚本在打包前将它移到产物根目录，与构建报告并列。构建失败或跳过验证时仍保留原位置，供修复使用。

## 集成接线与审核

`app_framework_2` 交付可浏览的 UI、路由和 `prototype_wiring_manifest.json`。API SDK 由 `api_sdk` 交付。集成脚本消费这些产物和包含采集 AAR 及其契约的 RC 包，通过现有接线契约连接 SDK 调用、输入来源与结果处理。

集成从已校验的副本读取原型接线清单。对于表单空校验，`app_api_bindings.json` 可以通过可选的 `prototypeValidationRules` 提供已确认规则。每条规则用 `interactionId`、`symbol`、`parameter` 定位方法和字符串入参，条件支持 `required`（非空）、`minLength`、`maxLength` 和 `asciiDigitsOnly`。缺失规则、冲突规则、未确认的接口映射和未接通的权限或业务分支进入审核清单，其余有效调用链继续处理。

确认的 API 规则可放入绑定分析入口的 `--requirements` JSON，顶层包含 `bindings` 和可选的 `prototypeValidationRules`。每条 API 规则用原交互的 `interactionId` 标识，`steps` 列出已经确认的 `originUri`、参数来源和调用顺序。若页面契约已记录同一交互，可直接引用它。也可用 `pageId` 和 `eventId` 指向已有事件，或者提供 `uiEvent` 的触发方法、输入来源及成功和失败接收方法，由现有 Compose 源码契约校验。显式规则无需页面提供 `AI_BINDING_HINTS`。SDK 缺失、目标含糊或源码位置无法核及时，该条进入审核。Android Views 和 Flutter 继续使用已有平台适配器。

集成输出 `integration_wiring_statistics.json`，汇总 `total`、`wired`、`review` 和残留模拟数 `simulated`，并记录交互、已知 SDK 操作或采集能力、源码位置及审核原因。新原型的待接线方法会切换到调用方的不可用分支，避免沿用模拟结果推进业务流程。缺少调用位置的交互和缺少业务路径的页面直接进入报告。旧框架产物中无法安全切换的占位方法标为待审核及残留模拟。即使缺少 API SDK 或采集包，也可以应用明确的本地规则并生成报告。

绑定分析先从交互描述和结构证据找到唯一的共用规则，再核对 Compose 类型化 UI 事件和 SDK。当前自动匹配覆盖启动版本检查和手机号确认。开发者可通过 APP 专用 `--requirements` JSON 的 `actionMappings` 按 `interactionId` 指定内部规则和参数，也可提供现有 `pageId` 和显式 `uiEvent`。同一交互的完整显式 `bindings` 优先于共用规则。绑定分析会把规则歧义和无法定位的事件或接口写入审核项。

登录或注册接线先保存新会话，再请求 `/user/getUserFullInfo` 并缓存完整响应。启动刷新可标记为 `account.profile.refresh_on_startup`，它仅在已登录时运行。同一会话的用户资料请求共用进程内缓存，会话切换时清除。对登录结果和 `loan.application.start`，只有 `rewrite == "N"` 才返回无需 KYC 的结果。申请时缺少缓存则暂缓，等待资料可用。`kyc.exit_to_home` 由 UI 的成功接收方法返回首页。
