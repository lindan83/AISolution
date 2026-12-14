# app_framework_2

入口为 app_builder2.py。上游先解析 PRD，将页面、交互、业务规则和待确认项写入 interaction_document.json。Framework 2 从该 JSON 及其引用的 HTML/CSS 生成原生应用。缺少 interaction_document.json 时，生成入口直接报错。

## 输入和生成

权限请求在解析交互时生成 `platformPermission`，供 Compose、Android Views 和 Flutter 使用。请求 SMS 权限或 SMS 权限组统一解析为 `android.permission.READ_SMS`，Android 宿主清单由框架写入。存在明确权限的交互必须连接系统请求和真实结果，禁止把它交付为原型权限占位。集成按结构化权限契约识别本地系统操作。

Android Views 手机号页的 `bind` 可以在 `super.onCreate` 期间提前到达。`android_phone_input.py` 修复已识别的绑定结构：模型和回调先保存，视图及监听器安装完成后才设置 `viewsReady`，由统一的 `attachPhoneObservation` 幂等安装订阅。同一模型复用订阅，模型替换取消旧订阅并过滤旧模型事件，订阅跟随 STARTED 生命周期，销毁时清理。生成及编译修复校验检查就绪顺序、主线程调度和取消条件。该规则仅在 Android Views 分支调用，不改变 Compose/Flutter。

Compose 源码契约通过 Tree-sitter Kotlin 分析函数声明、接收者类型、回调引用、局部调用和挂起操作。运行 Compose 代码生成前，在同一 Python 环境安装 `python -m pip install -r app_framework_2/requirements-kotlin.txt`。语法树校验源码证据，Gradle 编译验证完整工程的 Kotlin 类型和依赖。

UI 解析和代码生成请求共享相同的视觉输入，也会对多状态 HTML 中重复的 DOM、CSS 和内嵌图片片段去重。每个页面都按输入体积判断是否拆批。如果模型拒绝请求的上下文大小，框架只对被拒绝的批次继续拆分，按设计文档的状态顺序合并结果。缩减后仍超限的单个状态会单独报出页面、状态和输入大小。`result/<appid>/ui_pages/` 按分析请求的提示词和系统规则缓存通过校验的响应。启用缓存时，未变化的请求可以复用，缓存仍须通过当前状态和控件校验。

请求默认同时运行 3 个、每秒最多启动 0.5 个。可用 `--llm-workers 6 --llm-qps 1` 尝试更高并发，再根据 429 和排队时间调整；这两个参数作用于 UI 解析和分批代码生成。并发主要减少排队和整批耗时，不能保证单次模型响应变快。

```text
design-root/
  interaction_document.json
  stage2_screens/
    login/screen.html
    login/_theme/tokens.css
    login/screen_layout.draft.json  # 可选的控件/布局补充
    ...
```

HTML 所在目录由 pages[].htmlPath 或 uiRef.file 指定，不要求目录叫 stage2_screens。HTML 的本地 CSS、SVG、图片等依赖按相对路径读取；资源缺失、路径越界、状态/元素引用缺失在生成前报错。不执行设计稿脚本，不抓取远程资源。兼容交付文件中保留的 working/ 路径前缀。

页面的布局补充优先通过 `pages[].layoutPath` 指定，路径相对于设计根目录。声明的文件必须存在，且页面和状态标识应与交互文档一致。未声明时仍可使用页面主 HTML 同目录的可选 `screen_layout.draft.json`。

HTML 的 `src`、`srcset`、SVG `<image href>` 和 CSS `url()` 引用的本地 PNG/JPG/JPEG/WebP，以及受支持的 Base64 位图 data URL，都会映射为原生位图资源。Android 输出到 `app/src/main/res/drawable-nodpi/design_<name>_<path-hash>.webp`，Compose 用 `painterResource(R.drawable.<映射名>)`，Views 用 `@drawable/<映射名>`；Flutter 输出到 `assets/design/` 并登记 pubspec，用 `Image.asset`。原始路径与原生引用映射随 `localResources` 传入分析、规划和生成；`screens_manifest.nativeResources` 保留映射，生成代码遗漏位图引用时校验失败。Compose 修复步骤保留真实图片引用，不再换成占位块。

编码在 Python 内使用 Pillow，无需额外调用 ImageMagick、`cwebp` 或模型。包含位图输入的环境需安装 `python -m pip install -r app_framework_2/requirements-bitmap.txt`，Pillow 必须支持 WebP；缺少依赖时明确报错，不静默跳过转换。PNG 使用无损 WebP，保留透明度；JPEG 使用质量 85（若无损结果更小则选无损），保留方向和尺寸；已有 WebP 直接复用。源文件不改写，输出不重复打包原始 PNG/JPEG；`native_bitmap_resources.json` 记录转换方式及前后大小，WebP 不保证每张图都更小。动态 WebP 保留原文件，但原生 UI 的动画解码需另行声明；动态 PNG 未有动画契约时明确报错，避免静默丢帧。内嵌位图在内存中解码，并在生成输入中用资源引用替代 Base64。远程 URL 仍只作为设计参考。

交互文档需要 pages、stateViews、interactions 数组，身份字段分别为 screenId、id、id。多个状态可以共用页面的 HTML，也可以由 stateViews[].uiRef.file 各自指定独立 HTML。建议提供 uiRef.stateSelector 和 elementRefs。通常按 stateId 匹配 HTML 的 data-state；独立导出保留旧状态名时，可提供唯一匹配根节点的标签或标签加属性选择器。

应用级需求放在 `application`（技术栈、文案/货币/日期、输入校验、执行模式、生产契约、错误及缓存处理），公开配置放在根 `localConfig`。国家区号优先使用有效的 `localConfig.countryDialCode`（例如 `"234"`），其次使用 `application.phoneCountryCode`（例如 `"+234"`）。文档没有有效值时，从 `appid` 的最长国家后缀匹配包内 `resources/country_config.json` 的 `calling_code`。国家无法匹配或区号缺失时，生成前报错。解析后的区号写入 `screens_manifest.localConfig`，原生入口生成固定值并保留显式调用方覆盖，APP 不读取或打包输入 JSON。框架 2 不再读取 `app_local_config.json` 或 `<appid>_description.txt`，缺少交互文档时不会回退到这些文件。设计目录的 `platform_android_prompt.txt`、`platform_compose_prompt.txt`、`platform_flutter_prompt.txt` 均不再读取，也不参与缓存指纹。技术要求来自包内版本化基线；交互文档中的技术建议不能覆盖基线。

KYC 枚举通过 `appid` 的小写国家后缀读取 `resources/country_kyc.json`。字段按标签、语义说明等证据映射到枚举组。多位联系人的关系选项共用一组字典，各自保存选中的 `value`，界面展示 `label`。`fields[].dataSource` 引用的 KYC 文件继续提供 `regions` 和出生年份上下限，枚举选择使用国家目录。解析结果交付到 `screens_manifest.kycFormData`，无法确认的选项列入集成审核。

page/component 可使用显式 type；否则结合 hierarchyLevel、architecture.layers 和 callingPages 分类，无法确定时明确报错。浮层通过 sections[].level>=3 指定主体，callingPages 指定所属页面；不将目录名称或 H/O 前缀单独作为分类依据。组件关闭后的调用页快照保留映射，但不生成重复组件。独立组件可显式声明 type=component 并使用完整状态根。

```bash
python -m app_framework_2.app_builder2 design/xloan-nigeria \
  --platform compose --appid xloan-nigeria --appname XLOAN \
  --packagename com.example.xloan --manifest-only

python -m app_framework_2.app_builder2 design/xloan-nigeria \
  --platform compose --appid xloan-nigeria --appname XLOAN \
  --packagename com.example.xloan \
  --execution-mode parallel --llm-workers 3 --llm-qps 0.5 \
  --codegen-mode batched --codegen-batch-size 2
```

--manifest-only 只校验输入并输出派生清单和导航动作，不初始化模型、不生成工程，也不写入输入目录。参考视口默认取 pages[].viewport，例如 360x800；--viewport-width/height 可覆盖，不固定原生设备大小。只需选择 `--platform compose/android/flutter`，无需指定技术细节。

生成和 `--manifest-only` 都会先运行交互交付评估（依赖 `beautifulsoup4` 和 `jsonschema`），报告写入 `result/<appid>/interaction_delivery_assessment.md`。任务日志的 `stage=interaction_delivery` 记录结论、交付数量及每个问题的严重性、位置和原因。有阻断项时退出码为 1，评估仅需人工核对时可继续生成。

Android/Compose 的 `@string/app_name` 由框架根据 appname 确定性维护。生成及缓存中的 strings.xml 与框架应用名合并，保留其他 UI 文案；编译修复不得删除、重命名或改变此资源。生成前和交付前均检查应用名资源。

输出包含原生工程、screens_manifest.json 和生成诊断。interaction_input_inventory.json 记录设计根目录、使用的设计文件和输入指纹，interaction_navigation.json 记录本次提取的导航。交互文档、HTML/CSS 和布局 JSON 留在输入目录。生成阶段直接读取这些文件，原生工程只接收运行所需的资源。设计输入的变化会反映到输入指纹。

## XML 文案资源化

布局、菜单等 XML 的明确文本属性由脚本确定性抽取，支持 res/、src/main/res/、app/src/main/res/ 以及资源变体路径。单双引号、数字、符号和多语言文本均处理；保留 tools 预览属性、资源/主题引用及数据绑定。相同文案复用已有字符串资源，新文案写入 strings_gen.xml，并保留原资源。

写入后的完整工程和编译修复后的工程再次执行 XML 抽取与扫描。确认残留的 XML 硬编码会阻止交付；修复后资源变化会重新编译。string_resource_validation_report.json 记录 hardcodedXmlCount 和详细位置。源码中仅凭正则识别的疑似动态文案仍保留诊断，不自动改写业务表达式。

## 版本化 UI 技术基线

技术基线注册表位于 `resources/technical_baselines/registry.json`；同目录的三份内置提示词由框架维护，不读取设计目录的技术提示文件。

| 平台 | 基线 ID | 架构 | 导航 | 页面状态 |
|---|---|---|---|---|
| compose | compose-mvvm-nav3-v1 | MVVM / Kotlin | Navigation 3 | AndroidX ViewModel + Compose Snapshot State |
| flutter | flutter-mvvm-gorouter-v1 | MVVM / Dart | GoRouter 类型化路由 | ChangeNotifier |
| android | android-mvvm-intent-v1 | MVVM / Kotlin Views/XML | Activity + 显式 Intent | AndroidX ViewModel + LiveData |

Compose 采用 NavKey 类型化目的地、rememberNavBackStack、NavDisplay 和每个页面独立的 entry；调试页面索引直接向实际显示页面的返回栈添加对应 NavKey。通过保存状态和 ViewModel entry decorator 保持页面状态及模型生命周期。Nav3 runtime/ui 固定为 1.0.0，序列化插件固定为 Kotlin 2.4.21。

采用显式构造参数和宿主回调，不引入 DI 框架。Flutter 仅为类型化 GoRouter 路由保留代码生成器，不使用状态管理生成器。基线相关依赖固定版本。`--architecture MVVM` 只作为旧 XXL 任务的兼容参数；MVP/MVI 和自定义平台提示覆盖会被拒绝。Python `create()` 的 architecture 参数默认为 MVVM。

生成产物包含 `technical_baseline.json`，`screens_manifest.json` 和 `--manifest-only` 返回值包含 `technicalBaseline`。基线 ID、版本、依赖、提示词及实现/模板摘要参与缓存指纹。生成源码和编译修复候选必须通过基线校验，交付前再次检查实际工程及固定依赖。后续新增技术方案应发布新基线并完成完整流水线验证。

纯 UI 通过调试页面索引独立打开每个页面，无需先完成业务流程。保留已明确的本地跳转、输入格式/长度校验及 UI 状态；后端接口 SDK 和采集 AAR 留给集成阶段。业务事件通过既有原型接线契约交付。

## 路由和组件

导航从交互文档确定性提取，保留事件 ID、sourceStates、触发元素、guard、目标状态、说明和确认状态。页面间 routes 是允许的连线；actions 表达何时通过本地动作或宿主回调执行。没有显式 entry 时使用文档第一个业务页面作为初始展示，启动分支仍由宿主决定。

原型按交互文档实现明确的字段判空、格式校验和系统交互。需要校验但规则不明确时，调用默认返回通过的校验方法。权限能明确映射到平台能力时，声明并实际申请。待接入的权限和业务操作保留命名方法，其返回值只控制原型是否继续。每个调用方都提供退出分支，清除忙碌状态、保留草稿并提示当前操作不可用，供集成产物在缺少规则时使用。文档给出多个候选页时，采用明确指定的演示目标。缺少演示目标时，保留候选页路由，交由集成根据真实结果决定分支。

`routeType`、`delayMs`、`runtimeGuard` 和调用状态恢复标记随动作清单传递。原型执行已明确的页面和系统条件，接线阶段处理业务结果条件。`routeType` 缺省时先取 `navigation.defaultRouteType`，再回退到 `push`。

Android Views 的主容器在获取新 Fragment 的 ViewModel 前，必须调用框架提供的 attachMainContentFragment，将 Fragment 同步附着并限制为 CREATED。绑定页面模型、输入及回调后，再显示并推进至 RESUMED。已有 Fragment 保留其作用域模型和草稿。生成、编译修复及交付源码均检查这一顺序，修复不得修改框架附着函数；页面 bind 在主线程同步安装字段，后台调用才投递 Handler。

KYC 退出确认的“继续填写”和“关闭退出”分别处理。携带 kycExit 的已确认退出动作属于本地导航，不等待 SDK 接线；实际上一页和流程入口的首页兜底以派生导航规则为准。Android Views 用 @builder2-local-navigation 标记真实退出方法。页面批次先验证实际关闭控件绑定，assembly 再验证具体导航接收方；校验按真实绑定选择动作归属，不把未绑定的辅助方法标记误报成缺少方法。已确认页面拥有关闭监听时，assembly 不得反射私有弹窗或重装监听，脚本会清理仅用于重复监听的安装方法及其调用。编译修复和交付前继续校验，拒绝只有 callbacks?.onExitKyc 的占位实现。

### 原型接线清单

`app_framework_2` 生成并校验 UI 接线清单。API 绑定分析、SDK 与采集包安装以及业务接线由 `app_modules_integration_2` 处理。

`prototype_wiring_manifest.json` 随源码交付。`points` 列出交互 ID、触发控件、方法类型、源码路径、声明行和调用行，并用 `guardedContinuation` 标识经过源码校验的退出分支。`unresolved` 列出需要业务接线但缺少方法位置的交互。接线以明确的业务规则、平台能力或 SDK 契约为依据。

框架按交互 ID 和来源页为需要宿主处理的动作分配稳定事件 ID。Compose 的 `ui_binding_manifest.json` 记录实际触发方法、UI 入参与结果接收方法。业务分流接收方可声明 `{"source":"requiresKyc","type":"Boolean"}`，由框架把两种结果连到文档已声明的路由。缺少源码位置的业务事件进入 `unresolved`。

component 不进入业务路由表：生成属于调用页的 Dialog/Sheet/提示组件，关闭/选择回填保留调用字段、输入和联系人上下文。多 target 表示条件分支或返回原调用状态，不串联跳转。首页状态变体不自动按编号串联。

Compose 和 Flutter 的调试原型在应用内提供页面索引，Android Views 的 debug 包提供独立的 **Prototype pages** 启动项。每个独立页面都必须从索引打开实际注册的目的地。源码检查核对目的地和启动入口，Flutter 使用应用 `GoRouter` 的类型化路由。正式构建隐藏索引。导航清单中的 `documentedRouteCoverage` 记录仅从交互文档推导的业务路径，缺失路径进入集成审核。

local-state-preview 只用于设计评审。后续接线根据正式合同处理未定条件、异步结果、加载和错误状态。原型从已确认的动作和目标构建导航，业务结果由接线阶段提供。

Compose 共享底部页签可以使用 Material3 NavigationBar，或具有 selectableGroup、Role.Tab、输入状态驱动的选中值与真实 onClick 回调的原生 Row。仍只允许一个共享导航归属，不允许页面自行复制导航栏。Plan 的局部源码修复只接受 files 对象，保留其它共享源码及原 batches/assemblyFiles；不允许越界或改写计划元数据。

## 固定代码生成协议 v1

协议统一定义在 `generation_protocol.py`，适用于 Android Views、Compose、Flutter。每次代码生成和修复都提交严格 JSON Schema，并在请求回调及阶段合并前独立校验。

| 阶段 | 唯一顶层字段 | 用途 |
|---|---|---|
| plan | sharedFiles、batches、assemblyFiles | 共享源码及批次归属规划 |
| plan_metadata | batches、assemblyFiles | 仅修复明确的计划元数据错误，保留共享源码 |
| files | files | 单次生成、页面批次、宿主组装及所有局部源码修复 |

文件项严格为 `{"path":"…","content":"…"}`，计划批次和入口参数也按固定结构校验。不猜测别名，不接受额外字段、Markdown 包裹、重复 JSON 属性或非法数字常量。局部补丁路径限定为实际修复范围；批次和组装限制为本阶段归属路径。Compose 页面批次还允许必需的 `ui_binding_manifest.json`。

每阶段最多请求 2 个响应，JSON 解析错误、结构错误、源码及行为错误共用这一预算；请求层不再嵌套 JSON 解析重试。传输限流和超时仍由独立的有限调度策略管理。协议不合格的响应写入 `*.protocol-rejected-N.json`，不能覆盖已保留的源码或丢失原修复范围；耗尽预算后明确失败并保留完成阶段。

缓存键包含协议版本、阶段类型和原始提示词。历史完整响应只有在原始提示词指纹匹配、通过当前协议及全部语义校验后，才迁移至新键；历史别名补丁不作为完整响应恢复。`progress.json` 记录协议版本。模型适配器保留所请求的 Schema，不能静默降级成仅要求 JSON 的模式。新增协议需明确版本及回归边界，避免增加格式猜测。

## Compose 内容入口契约

`compose_lifecycle_contracts.py` 统一规划、页面生成和源码修复的内容入口规则。权限正文 `permission_notice` 和个人资料 `personal_profile` 使用集成层分发：事件仅声明 `onLoad` 与本地初始化方法，不声明 `operationMember`，本地方法也不能通过操作槽、协程或辅助方法调用接口，不能直接调用成功接收器来伪造结果。KYC 资料保留已声明的可空 suspend 适配器方式；首页资料保留其适配器方式。

本地滚动重置采用固定的 `LOCAL SCROLL RESET v1` 规则：允许 `viewModelScope.launch { scrollState.scrollTo(0) }`，其中状态必须是模型持有、以原生 `ScrollState(0)` 构造的不可变属性；作用域及类型须有正确的 AndroidX/Kotlin 源码证据，使用默认上下文，协程只包含这一条归零调用。本地 UI 操作不会因为包含 `launch` 被当成接口调用。任意异步任务、接口或结果接收器、延时、非零目标、局部变量/自定义类型冒充以及后台上下文均不符合该规则。

四种内容入口均要求实际的无参模型方法、页面顶层唯一的 `val entry = model::method`，以及在 `LaunchedEffect(model)` 内直接调用一次 `entry()`。未使用的引用、点击时加载、循环或条件中加载、错误生命周期键和重复调用均不能作为入口证据。

协议元数据在物化操作属性之前校验，报错区分非法操作槽、缺少方法和缺少实际生命周期调用。修复范围包括事件清单、真实模型文件和页面文件。只删除 `operationMember` 而保留模型中的适配器执行仍会失败；返回合法 `files` 补丁后须重新通过所有源码及行为校验。已保留共享接口中的操作属性可以保持声明和未绑定状态，以遵守文件归属；不能在本地入口执行。

`operation_members.py` 统一所有操作的完成结果契约：每个 `operationMember` 必须有一个模型成功接收器及一个显式 typed argument。Unit 完成固定使用 `{"source":"completed","type":"Unit"}`，模型接收器接受 `Unit` 参数；`arguments: []`、nullable Unit、response Unit 或 `completionType` 等替代元数据不能代替该参数。该规则同时覆盖首页资料预热、KYC 提交、OTP 发送和渠道切换，不按方法名猜测返回类型。

共享规划和页面批次使用同一份完成结果规则。新接口应直接声明 typed receiver；若保留接口要求无参 callback，则在页面模型保留 override，增加同名 Unit overload 承载真实状态更新，原 override 可委托到 typed overload。首页的未绑定操作在设置 busy/loading 前直接返回；绑定后等待操作完成，再调用 typed receiver，错误和取消分别处理。不能为满足校验把缺失业务数据改成 Unit 或伪造成功。

## 并发和模板

调度与 app_framework_1 一致：job_scheduler.py 的串行 Scheduler 和并发 ParallelRequestScheduler 共享限流、重试、超时与 close 逻辑；默认 3 workers、0.5 QPS。UI 分析按页面并发，同页全部状态在一个任务中；代码生成采用共享契约规划 → 页面批次并发 → 导航宿主组装，文件归属互斥并匹配规划的签名。

template/ 同步自 app_framework_1 并随本包独立分发，无需运行时导入框架 1。Compose 基线固定 Navigation 3；框架确定性补齐固定版本的导航和 ViewModel 依赖。

工程模板的稳定版本基线（2026-11-20）：Android、Compose、Flutter Android 均使用 AGP 9.5.1、Gradle 9.9.2、Kotlin 2.4.21；Compose BOM 为 2026.11.01。Gradle 运行环境使用 JDK 21，应用 Java/Kotlin 字节码目标为 JVM 17。生成文件和旧代码缓存写入前，会确定性移除外部 Android Kotlin 插件，并将明确的 JVM 17 kotlinOptions 转换为 compilerOptions。编译修复不得重新引入旧插件或关闭内置 Kotlin。AGP 9 使用内置 Kotlin，根构建脚本按官方方式声明新版 KGP runtime，页面模块不再应用 `kotlin-android`；Flutter 使用 `ApplicationExtension` 和 `compilerOptions`。Android/Compose 的 compileSdk 为 37.1、targetSdk 为 36；Android View minSdk 为 23，Compose minSdk 为 24（新版 Material 3 要求）。Flutter 的 SDK 版本由 Flutter SDK 提供。

六套模板的 Wrapper JAR 和 Unix/Windows 脚本同步为 Gradle 9.9.2，分发 ZIP 固定 SHA-256 校验。版本依据：[AGP 官方发布说明](https://developer.android.com/build/releases/agp-9-5-0-release-notes)、[Gradle 官方稳定版信息](https://services.gradle.org/versions/current)、[内置 Kotlin 升级方式](https://developer.android.com/build/releases/agp-9-0-0-release-notes#upgrade-to-a-higher-kgp-version)。后续新建工程使用此基线。

Flutter 组装任务必须提供工程根目录的 `pubspec.yaml`。只有应用 Dart 源码自动放入 `lib/`；Android 宿主文件放入 `android/`，配置、资源和测试保持各自的工程路径。旧缓存中误放到 `lib/pubspec.yaml`、`lib/android/` 的文件在写入时恢复正确路径。运行库与注解生成器必须使用兼容版本，不允许用 `dependency_overrides` 强制覆盖 analyzer/build/source_gen/build_resolvers 来掩盖版本冲突。

底层导航分析工具保留历史 Navigation 2 识别能力；新生成工程的基线检查拒绝 Navigation 2，只允许 Navigation 3 的 NavDisplay。导航分析支持通过共享 Composable、尾随 content lambda 和私有页面分发函数组合的调用链。Activity 的 setContent 或当前渲染函数通过 CompositionLocal 提供 typed graph 时，继续追踪 graph 的成员属性、简单 getter、lambda/成员函数引用与类成员 Composable；未绑定的 provider 或未使用的 renderer 不能作为页面接入依据。校验从无参数 AppNavHost 追踪实际可达函数，核对页面及包装函数的必需输入；未被调用的页面分发函数不能作为页面接入依据。Navigation 3 API 必须来自真实导入或完整限定名，页面内部 UI 控件由独立的源码/编译检查处理。

Flutter 修复流程在自定义修复策略下也执行缺失依赖修复，并按真实注解声明重建已有及缺失的 `.g.dart`。依赖或源码变化后重新生成，同一输入指纹的重复检查复用本轮结果。生成器失败原因和日志传入后续修复任务，失败不能被分析器的成功退出隐藏。默认检查为 `flutter analyze --no-fatal-infos`，错误和警告仍会阻止通过；通过后还须执行 `flutter build apk --debug`，将 Android 构建错误送入相同修复流程。

编译失败进入 OpenHands 修复阶段时，默认读取本框架目录中的 `skills/ui-build-repair/SKILL.md`，并将完整 skill 复制到该修复任务的临时目录供 worker 使用。显式 `--repair-skill-dir` 可指定其他本地目录。缺少本地 skill 时明确报错。`build_verification_report.json` 的 `repairSkill` 记录本地来源、原始路径、版本和 SHA-256。编译直接通过时无需加载 skill。

默认 OpenHands 编译修复可修改工程内源码、资源、Manifest、Gradle/settings/wrapper、pubspec、锁文件、分析配置和绑定报告。修复任务要求保留 UI、路由、页面/事件身份和宿主接口行为，接口变更同步更新调用方。验证候选工程后，将实际验证后的生成文件和锁文件导入目标工程，再独立验证目标。两次验证均通过，或出现一致的新诊断时保留修复进展。依赖解决后新出现的源码错误进入下一轮修复和报告；诊断日志、Flutter 机器缓存及构建缓存不作为项目补丁导入。

AI 修复默认不设固定轮数上限，受 `--repair-time-budget-seconds`（默认 1200 秒）约束，避免依赖修复和源码修复用完两轮后仍有错误却提前结束。可显式指定 `--max-agent-rounds` 限制 AI 修复轮数；达到上限报告 `repair_attempt_limits_exhausted`，达到总时间预算报告 `repair_time_budget_exhausted`。已接受的修复进展会清除之前的停滞/拒绝原因。

L1 是编译器证据支持的确定性 import 修复；只有依赖解析失败等无适用源码诊断时跳过。L3 是本地 skill 驱动的 AI 修复，先修改临时候选工程，再独立验证候选和实际目标。诊断去重后按类别记录；依赖解决后才出现的源码错误标为 `dependency_resolution_unblocked`，不同阶段的错误数不能直接比较。worker 的超时、退出码及 PTY 故障记录到 `agent-result.json` 和修复历史。

OpenHands 终端的 PTY 出现 EIO 时重置终端并返回明确失败观察，不自动重放可能修改文件的命令；文件修改保留，shell 局部状态需要恢复。若 worker 超时或终端失败前留下源码修改，仍可进入完整补丁检查、候选构建和目标构建以验证这些修改；无变化、重复诊断或校验不通过的补丁不会导入。临时 `.log` 不作为源码修复进展。

OpenHands 修复子进程缺少 SDK/tools 时，用该子进程的 `sys.executable -m pip install openhands-sdk openhands-tools` 自动安装并重新验证导入；已有可用依赖跳过安装。Linux/macOS 按解释器路径加安装锁，pip 安装最多等待 180 秒，并受整个修复子进程超时限制。安装失败或 SDK 不兼容时返回 `agent_unavailable`，停止无效重试，报告记录解释器及失败原因。运行环境需要 pip、安装权限和可用的包下载源。

生成校验、环境检查、编译、OpenHands、依赖安装和补丁拒绝的错误同时保存在诊断文件并通过本目录的 `log_utils.py` 输出到任务日志，异常包含具体消息和堆栈。完整诊断文件按块输出，保留摘要之外的早期错误；日志对环境凭据及含用户名/密码的下载源 URL 脱敏。这些模块均为本框架独立副本，不引用 app_framework_1 的实现。

注解生成器事务只提交其拥有的生成文件和依赖产物，保留业务源码。Flutter 自动迁移的本地 SDK 路径和分析配置由目标分析步骤自行更新。APK 日志明确指出构建工具低于 Flutter 最低要求时，按当前 `FLUTTER_HOME` SDK 的模板版本升级 Gradle/AGP/Kotlin。注解生成和依赖修复使用同一构建环境中的 SDK 路径。

针对编译日志明确指出的 Gradle API 错误，保留生成任务和依赖，将被遮蔽的 `java.util.Properties()` 改为显式导入，将 JVM 17 的旧 `kotlinOptions` 改为 `compilerOptions`。AGP 9 旧扩展被弃用时迁移到 `ApplicationExtension` 和内置 Kotlin，保持 Kotlin 源码及 JVM 目标；迁移后重新打包验证。

从项目根目录运行：

```bash
python -m app_framework_2.app_builder2 --help
```

也可直接运行 `app_framework_2/app_builder2.py`。函数调用使用 `from app_framework_2 import app_builder2`。

所有项目内导入使用本包的相对导入，模板也位于本目录。修改当前目录中的模块不会改变其他目录的副本。第三方 Python 包仍由运行环境提供。

Android/Compose 及 Flutter Android 工程保留基础网络权限 `android.permission.INTERNET`。框架在生成文件写入后、缓存恢复后和每次编译/打包前补齐主清单中的权限，并移除该权限的 `maxSdkVersion` 或 `tools:node="remove/removeAll"` 限制，避免生成或修复代码覆盖模板后丢失网络权限。该权限独立于设计稿中的模拟授权文案。

输出、设计稿、模型配置等参数保留原语义，默认相对路径仍相对于运行工作目录。

`module_manifest.json` 记录模块清单；模板直接从本目录的 `template/` 读取，随整个框架目录一起打包，无需生成或解压 `template.zip`。后续维护直接修改本目录，不再从根目录同步源码。

在项目根目录执行 `python compress_zip.py app_framework_2`，生成 `app_framework_2.zip`。ZIP 顶层为本目录的 Python 文件，保留 `template/`、`skills/` 等内部资源目录，无外层 `app_framework_2/`。部署需包含整个框架目录及其本地 skill。GLUE 下载整个框架 ZIP 后一次解压所有内容，模板和 skill 即可直接读取，不需要第二次解压。当前 APP dev/prod GLUE 调用截图框架，下载的是 `app_framework_1.zip`。
