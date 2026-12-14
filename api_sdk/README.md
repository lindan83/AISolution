# api_sdk

入口为 `api_sdk_generator.py`。

- api_sdk_generator.py：SDK 生成入口，包含 Kotlin、Java、Dart 源码模板。
- kotlin_runtime_templates.py：Kotlin Retrofit/Gson 运行时模板。
- sdk_build.py：依赖清单、临时编译工程和编译修复协调。
- sdk_security.py：源码及 APK/AAB 原始接口信息检查。
- sdk_repair_worker.py、openhands_utils.py：编译修复子进程及 OpenHands 配置。
- common_utils.py：SDK 使用的包名校验、源码归一化和 ZIP 打包工具。
- llm_provider.py、llm_request.py：模型接口及请求对象。
- litellm_provider.py、gemini_provider.py、claude_code_provider.py：三种模型提供方。
- git_utils.py、log_utils.py：产物上传及日志。

从项目根目录运行：

```bash
python -m api_sdk.api_sdk_generator --help
```

也可直接运行 `api_sdk/api_sdk_generator.py`。函数调用使用 `from api_sdk import api_sdk_generator`。

所有项目内导入使用本包的相对导入。修改当前目录中的模块不会改变其他目录的副本。第三方 Python 包仍由运行环境提供。

源码模板和 SDK 编译修复代码都随包分发。应用生成框架可以独立部署。

输出、API 文档、模型配置等参数保留原语义，默认相对路径仍相对于运行工作目录。

`resources/country_config.json` 提供全局 `Accept-Language` 的语言设置。生成器按 `appid` 的最长国家后缀匹配配置，例如 `myapp-congo-kinshasa` 使用 `congo-kinshasa` 的语言。未匹配或配置不可读时使用 `en`。Kotlin、Java 和 Dart SDK 都生成该默认头。

`module_manifest.json` 记录模块、资源和文件 SHA-256。后续维护直接修改本目录。

打包前更新 `module_manifest.json` 中所有模块和资源的 SHA-256，再运行
`python compress_zip.py api_sdk` 生成 `api_sdk.zip`。将 ZIP 发布到 GLUE 下载地址，
默认是 `https://app.xcreditech.com/build_tool/tool/ai_solution/api_sdk.zip`。
可通过任务参数 `--ai_py_lib_url` 或环境变量 `AI_PY_LIB_URL` 指定地址，任务参数优先。
ZIP 包含顶层模块和 `resources/country_config.json`。dev/prod GLUE 验证 ZIP 条目、
模块/资源 SHA-256 和必需模块后安装到 GLUE 脚本所在目录，并注册为 `api_sdk` 包路径。
本次发布的脚本版本为 `v7`；先发布 ZIP，再更新相应 GLUE 脚本。

## SDK 依赖与编译验证

生成目录包含 `sdk_dependencies.json`（依赖、工具链）和
`build_verification_report.json`。Android 依赖同时写入 `api_manifest.json`；
Dart 包的版本也在单独的依赖清单中。Kotlin 目前由 Python 模板覆盖
Retrofit/Gson 的 JSON 及 JSON + Multipart 组合，其他 Kotlin 组合沿用 AI 生成并定向补齐缺失类型。
Java、Dart 的运行时继续使用 Python 模板。

写盘时默认在临时目录编译。Android 临时工程使用 Gradle 9.3.1、
AGP 9.1.1、JDK 17 或兼容版本和 Android API 36。执行机找不到 Gradle 时，
使用 ZIP 内的 Wrapper 下载并校验 Gradle 9.3.1。离线构建需要预缓存 Gradle，
也可以用 `API_SDK_GRADLE` 指向已安装的 Gradle 或 Wrapper。若执行机用 Java 11
运行 XXL-JOB，可用 `API_SDK_JAVA_HOME` 指定 SDK 编译专用的 JDK 17 或 21。
默认会检查 `JAVA_HOME`、PATH 和系统 JDK 安装目录。Android 编译读取
`ANDROID_HOME` 或 `ANDROID_SDK_ROOT`。Dart 优先使用 `API_SDK_DART`，其次使用
`FLUTTER_HOME` 下的 Dart 或 PATH 上的 Dart，再执行分析和编译。Android Protobuf 使用 Gradle 解析
固定版本的 protoc。Dart 临时工程解析固定版本的插件，需提供 protoc，
可用 `API_SDK_PROTOC` 指定路径，或用 `API_SDK_PROTOC_GEN_DART` 指定预装插件。
临时工程、编译缓存和生成的协议中间文件不进入源码包。编译失败时保留
已有产物，并在产物目录旁写入 `<appid>.build_verification_report.json`。

CLI 支持 `--build-offline`、`--repair-backend` 和
`--skip-build-verification`。GLUE 参数分别是 `--build_offline`、
`--repair_backend` 和 `--skip_build_verification`。修复后端默认是
`openhands`，可显式设置为 `none`。OpenHands 仅在
编译发现源码错误时启动。执行机需要安装第三方 Python 库
`openhands-sdk`、`openhands-tools`，并配置 OpenHands 模型。修复候选通过重新编译后才进入产物。

## 原始接口信息与发布包检查

运行时代码不保存原始路径、原始接口名称或原始参数映射。日志只输出混淆 URI
和 wire key；不再生成 `SdkApiLoggingMetadata`，日志开关不影响此规则。
接口类型、注册表 id 和实体属性使用稳定的不透明名称。Dart 实体的
`toJson/fromJson` 使用服务端 wire key；网络 Adapter 继续使用原有 wire key。
缺少、为空或为 null 的 `key` 使用 `originalKey` 作为传输字段名。
这一回退在实体、Adapter、Multipart 和 API 清单中保持一致；代码中的实体属性
仍使用不透明名称。没有服务端改名的传输字段可保留原始名称，不能用客户端
自行改名替代服务端协议。

这会改变 SDK 的公开类型和属性名称。接入方根据 `api_manifest.json` 中的
接口 `id`、实体字段 `sdkName` 和 `sdkPath` 重新生成调用代码。
`path/name/originUri` 留在清单中供开发工具定位业务含义。
`api_clean.json`、`api_manifest.json`、`ai_generation_manifest.json` 和
`USAGE.md` 是开发输入/文档，不能作为 APP assets/res/raw 打包。
原始信息可保留在源码注释中，安全检查会检查去除注释后的代码和字符串。

```bash
python -m api_sdk.sdk_security outputs/api/sobaguita-angola --report reports/source-security.json
python -m api_sdk.sdk_security /path/app.apk --api-doc outputs/api/sobaguita-angola/api_clean.json --report reports/apk-security.json
python -m api_sdk.sdk_security /path/app.aab --api-doc outputs/api/sobaguita-angola/api_clean.json --report reports/aab-security.json
```

检测失败时返回退出码 1。发布包检查解压每个条目，覆盖 DEX、原生 `.so`、
资源和嵌入的清单；Dart AOT 在 `.so` 中，不能只搜索 Java 反编译结果。
扫描完整原始路径和可识别的接口名称；`list/add` 等普通短词不作为单独的
接口名匹配，避免命中系统 API。源码检查另检查生成层中的原始参数字符串，
服务端 wire key 和标准响应包字段按协议保留。检查通过只说明当前扫描范围
未命中；最终必须检查重新集成和构建后的 APK/AAB。

发布包检查还会把 `getResult/register` 等通用接口词的匹配写入
`ambiguousNameHits`。这些词也会出现在协程、Flutter 和图形库符号中；
它们的完整原始路径、旧接口类型名和元数据标识符始终检查。
用 `--strict-names` 可将这类裸名称匹配也视为失败，便于逐项人工核查。

AGP 的内置 Kotlin 编译器需要单独设置 Kotlin 源码目录。验证工程同时设置
Java/Kotlin sourceSets，并检查已声明 Kotlin 类型是否存在实际 class 文件，
避免 Gradle `NO-SOURCE` 导致的假通过。旧 OkHttp 协程模板按已固定的依赖版本
显式声明内部协程 API OptIn；空字符串列表使用 `emptyList<String>()`。
