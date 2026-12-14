# XLOAN Nigeria 输入数据评估

评估日期：2026-11-19。依据当前仓库的 `app_framework_2` 实现、项目 HTML、布局 JSON、交互文档和文件校验结果。

后续更新：本报告记录框架改造前的输入兼容性。app_framework_2 已增加 interaction_document.json 直接接入、同文件状态投影和组件提取，原输入格式缺口已处理；业务规则待确认问题仍保留。当前使用方式见 ../../app_framework_2/README.md。

结论：**现有文件足以作为页面结构和视觉实现的设计源；经过输入适配，可生成原生 UI、状态模型、事件回调和已明确的导航骨架。当前目录不能直接交给 app_framework_2，且不足以生成业务规则完整、所有流程闭环的路由实现。**

本次完成静态核对及框架清单校验器的最小复现，没有调用生成模型、生成 App 或执行原生编译，也没有重新进行逐张截图的视觉批准。

## 1. 文件完整性和可分析性

| 数据 | 实际核对 | 用途及判断 |
| --- | --- | --- |
| 页面设计 HTML | 20 个文件、98 个顶层页面状态 | DOM、CSS、内联 SVG 足以分析布局、文案、装饰和可见控件 |
| `screen_layout.draft.json` | 20 个；状态集合与 HTML、交互文档一致 | 有分区、元素 ID、元素类型、各状态文案、CTA 状态和来源说明，适合作为结构补充 |
| `look/*.png` | 98 张；各状态均有对应文件 | 可用于后续实现的视觉对照；本次只核对覆盖关系，未重新看图审批 |
| `_theme/tokens.css` | 20 份，内容哈希全部一致 | HTML 引用的 48 个 CSS 变量均有定义，可还原主题；缺少独立 tokens JSON 不阻塞基于 CSS 的 UI 生成 |
| `pages` / `stateViews` | 20 个设计项、98 个状态视图 | 有 PRD ID、screenId、文件、状态选择器、分区和元素引用 |
| `interactions` | 269 条；source/target 状态 ID 全部存在 | 能追溯动作，但同时包含业务规格、预览行为和待确认规则，必须区分 |
| 元素引用 | 1,849 个 stateViews 元素引用、526 个触发 UI 引用 | 按 screenId + stateId + elementId 核对，未发现缺失元素 |
| 本地资源及哈希 | HTML 的本地外部资源引用可解析；60 个已交付 HTML/布局/CSS 哈希与记录一致 | 已交付设计源没有发现资源断链或哈希差异 |
| `fields` | 26 条，全部 `required=待确认` | 可提取字段标识和控件意图，不能推导实际表单完成条件 |

这些数据比只有截图更适合分析页面结构。HTML 中的输入框主要是 `div/span` 加 `role` 绘制的固定状态；布局 JSON 和 fields 补充了 input/select 等意图。生成原生 UI 时应转为真正的输入、选择和勾选控件，不能直接沿用 `aria-readonly=true` 将业务字段做成只读，也不能将展示样例写成真实用户默认值。

布局 JSON 不是框架 UI 分析结果的同构数据。源文件使用 `screen`、`sections[*].elements`、`states[*].cta`、`textByState` 等字段；框架归一化结果需要 `screen_name`、`states[*].layout`、`states[*].components` 等字段。将源布局 JSON 直接送入 `normalize_screen_data` 会遗漏主要元素结构，须转换或继续由 HTML 分析生成。

## 2. 与 app_framework_2 输入契约的差距

| 要求 | 当前项目 | 判断与处理 |
| --- | --- | --- |
| 根目录 `PRD.md` | 缺失；布局 JSON 的 `screen.request.raw` 保留部分 PRD 文本，交互文档有流程与范围说明 | 硬性入口缺口。补入原 PRD 最可靠；也可整理为派生 PRD，但须明确来源及未定规则 |
| 根目录 `html/` | 当前为 `stage2_screens/` | 硬性目录缺口；建立适配目录，复制或转换设计源 |
| `html.json` 清单 | 缺失；`interaction_document.json` 是不同 schema | 清单缺失本身允许框架先调用模型生成，但不能用交互 JSON 替代。为保留准确状态与组件归属，建议适配时显式生成清单 |
| 每个状态对应唯一 HTML 文件 | 同屏所有状态在一个 `screen.html` 中，通过 fragment/CSS 切换 | 硬性契约不兼容；当前校验器禁止同一路径分配给多个状态，应拆分为单状态 HTML，或修改框架支持 stateSelector |
| 页面/组件类型和 owners | `pages` 包含 H 类页面及 O01–O05 浮层；有 callingPages 和层级，但没有框架清单 | 将五类浮层登记为 component，绑定所属页面、适用状态及真实触发元素 |
| 页面/状态描述 | 交互文档和布局 JSON 中有丰富说明，缺少框架读取的页面 `.txt` | 从规格抽取到 `prompt/*.txt`，通过 `commonDescriptionPath` / `descriptionPath` 关联；保留 pending 标识 |
| 参考视口 | 设计为 360×800；框架默认 390×844 | 生成时指定 `--viewport-width 360 --viewport-height 800`，仍要求原生实现适配实际设备 |
| 应用和平台说明 `.txt` | 缺失 | 不是标准 create/CLI 的硬阻塞：当前 helper 可回退到 PRD 和内置平台说明；自定义布局/交互要求仍建议放入页面 prompt |

框架代码没有自动加载 `interaction_document.json`、`screen_layout.draft.json` 或 `look/*.png` 的接入逻辑。只移动 HTML 并补一个 PRD，会让大部分交互细节留在生成上下文之外。独立审计 JSON 或自定义 `routes.json` 也不会因放在目录里就自动生效。

已直接调用实际 `validate_manifest` 验证两个不兼容点：

```text
interaction_document.json 作为清单：
ValueError: html.json requires schemaVersion=1 and an items array

两个状态引用同一个 HTML：
ValueError: HTML assigned more than once: html/screen.html
```

相关实现：`app_builder2.py:2807`（入口检查）、`:3116`（应用/平台说明回退）、`:3187`（状态及描述读取）、`:3239`（页面与组件组装）；`builder2_utils.py:2204`（清单校验）。

## 3. 页面与组件建模

20 个设计项不能直接等同于 20 条独立业务路由。

| 设计项 | 建议模型 |
| --- | --- |
| startup、permissions、permissions_offline、login、otp | 启动、权限及登录页面；跨页转移由明确事件或宿主结果驱动 |
| personal、working、family | 三步资料页面，共享资料上下文；返回及浮层关闭保留输入 |
| submission（O01） | family 的确认/提交 Dialog；提交结果由宿主提供 |
| single_choice（O02） | personal / working / family 复用的选择 Sheet；传入字段 ID、选项、当前值和结果回调 |
| date_picker（O03） | personal 的日期选择 Sheet；回填生日，保留原页面数据 |
| evaluation（O04） | home / home_credited 的评估等待组件；显示时机、结束及关闭策略待确认 |
| data_reminder（O05） | home / home_credited 的数据使用提醒 Dialog；Agree/Disagree 的业务后果待确认 |
| home、home_credited、home_refused、home_reviewing、home_disbursing、home_due、home_overdue | 首页互斥业务状态；应由实际状态切换，不按编号串联跳转 |

若先保留现有 H 类设计项身份，可登记为 15 个 page + 5 个 component（页面设计状态 71 个、组件设计状态 27 个）。首页七类设计还可合并为一个逻辑 Home page，此时为 9 个逻辑 page + 5 个 component；须在清单中明确保留原设计映射和各业务状态，不能仅凭目录自动合并。

浮层 HTML 包含调用页面的固定背景，personal/family/home 的部分状态又内嵌同类浮层。适配时应分离“调用页面 + 打开组件”的组合展示与可复用浮层主体，避免生成重复表单或两套弹窗逻辑。日期等子控件、同意勾选、浮层调用字段和联系人列表仍需要进入运行时状态模型；fields 的 26 条业务字段不等于全部 UI 状态字段。

单状态 HTML 拆分不能只截取一个 section：例如 login 的 SVG symbol 定义放在首个 empty section 中，后续状态通过 `<use href="#...">` 复用。拆分须保留 head/CSS、公共 SVG defs、本地资源和对应状态 DOM。对于组件 owners，trigger.elementId 必须在声明的每个 pageState 中真实存在，不能把该字段套用到所有页面状态。

## 4. 路由和行为的实际充分性

交互条目的实现标识为：209 条 `specification-only`、26 条 `pending-product-rule`、34 条 `local-state-preview`。这表示规格描述的丰富程度，不代表 269 个可执行动作已实现，也不等同于 209 个业务规则已确认。

需要同时检查 implementationStatus、boundary、guard、note 以及 pendingProductConfirmation。`specification-only` 中也包含模拟转移、范围外动作和未定条件；`local-state-preview` 是固定画稿切换，应保留为视觉测试素材，不应转成提交成功、字段完成或真实跨页导航。

| 能力 | 当前数据能支持的范围 |
| --- | --- |
| 控件与事件槽位 | 足够：点击、输入、清除、选择、勾选、滚动、返回等有元素引用 |
| 三步页面导航 | 页面顺序明确；Next 的真实完成条件未知，宜暴露回调/宿主判定 |
| 浮层开启、关闭及回填 | 主要调用关系明确；须传入调用字段、原值、联系人身份及上下文，部分遮罩/返回策略仍为本地选择 |
| 权限页加载失败及重试 | 成功/失败分支有描述；网络识别、重试策略和正式内容来源未定 |
| 登录页到 OTP | 短信发送成功后显示 OTP 的意图明确；实际成功判定与请求契约未定 |
| 首页状态呈现 | 七类状态外观足够；切换来源、优先级、刷新及时间计算不足 |
| 整体业务路由闭环 | 不足：启动、权限结果、OTP 成功、资料提交成功等关键路由未定 |

当前框架 `generate_navigation` 输出、`validate_navigation` 保留的结构只有：

```json
{
  "start_screen": "startup",
  "routes": [{"from": "login", "to": "otp", "type": "push"}]
}
```

此例仅说明框架格式，不是可批准的最终路由计划。结构无法独立编码原文中的 triggerElementIds、sourceStates、guard、异步结果、参数、关闭结果和返回策略；校验器还会按 from/to/type 去重。业务条件可以写入页面 prompt 并生成回调实现，但导航 JSON 本身不能作为完整交互契约。

尤其是 O02/O03 的多个 target，原文说明其含义为“回到调用前状态中的一个”。应实现 dismiss/result callback 并保留页面状态，不能将数组展开成多个导航，也不能关闭后强制回到 empty。O04 的 58s/1s 是快照，不能据此实现计时结束自动成功或自动跳转。

要让路由和动作可机器校验，建议适配层保留单独的事件契约：eventId、screenId、sourceStates、elementId、eventType、actionKind、confirmationStatus、condition、outcome、targetPage/targetState、参数映射及返回策略。若要框架直接消费它，需要新增加载和校验逻辑；仅生成文件不会生效。未定条件使用宿主回调，不默认成功。

## 5. 影响业务闭环的主要缺口

1. 启动：首次/已登录、冷/热启动、初始化失败或超时的去向。
2. 权限：申请类型、Agree/Refused 后果、拒绝能否继续、系统权限结果与路由。
3. 登录：手机号格式、国家码修改性、OTP 触发方式、重发间隔/次数、语音流程和新老用户成功去向。
4. 资料：所有字段必填性和校验；除 Male/Female 外的选择枚举；联系人列表 schema、数量、去重、删除规则。
5. 提交：成功目标、失败重试/幂等、提交中取消及返回策略。
6. 首页：状态来源/优先级、额度与日期等数据来源、评估等待结束及异常恢复。
7. 外部入口：借款、还款、Repay、Profile 目标明确在本期范围外。可保留宿主事件入口，不能声称本项目包含这些目标页面。

尼日利亚本地化也有待确认项：+234、₦20,000 为已选展示方案；County、联系人 `Fill in the 9-digit number` 和原 PRD 文本中的 +254 示例须带来源保留并明确配置。不能用联系人提示推导登录手机号长度。固定金额、示例号码、生日、到期日期和倒计时均不可当作运行时业务数据。

## 6. 交付路径和质量状态

当前可直接解析的 `pages.htmlPath` 和 stateViews 的主要路径为 `stage2_screens/...`；但 triggerUiRefs 的部分 file、metadata、delivery、qualityCheck 中仍保留旧工作区的 `working/...`、`offline/...`、`inputs/...`、`logs/...` 和服务器 URL。

本目录没有原 PRD、copy deck、独立 tokens JSON、offline 文件及原始日志。这不影响已交付 HTML/CSS 的结构提取，但影响交付路径一致性、来源核验和旧评审链接使用。适配层须选定本地项目根为唯一 pathBase，重写工作区前缀，区分“本次输入文件”与“历史来源/评审记录”。

现有 `qualityCheck.status=passed` 和 cross_check 的通过针对设计稿/离线评审范围；布局 JSON 仍为 draft，delivery 为 working-not-approved。它们不能证明 app_framework_2 接入成功、原生编译通过、生产交互正确或所有文案已确认。

## 7. 建议的最小适配产物与验收

建议建立独立适配目录，保留原始设计源：

```text
framework2_input/
  PRD.md
  html.json
  html/
    login/empty.html
    login/focused.html
    ...
    _theme/tokens.css
  prompt/
    login.txt
    personal.txt
    single_choice.txt
    ...
```

清单基础字段为 `schemaVersion=1`、`prdPath="PRD.md"`、`pathBase="."`、items；每项指定 id、type、prdSections 和 states；每状态使用 name、relativeHtmlPath，以及可选 descriptionPath。组件提供 owners/pageStates/trigger，未定关系显式记录 needsConfirmation 或 unresolved。

适配工作按以下顺序即可推进，不需要重画所有页面：

1. 补齐或整理 PRD，统一文件基准路径，拆分单状态 HTML 并保留资源。
2. 建立 page/component/state 清单和 owners；明确首页业务状态映射。
3. 抽取公共及状态 prompt，保留字段语义、明确动作、未定条件和范围外入口；隔离评审工具行为和固定样例。
4. 运行真实清单校验，核对状态唯一覆盖、组件触发元素和所有本地依赖。
5. 以 360×800 参考视口生成 UI/状态/回调及确定导航，再做原生编译和关键输入、返回、浮层回填验证。
6. 在产品规则及宿主契约补齐后，再验收启动→登录→资料→首页的业务闭环；本期范围外页面仍由外部宿主处理。

最终判定：**页面结构分析：充分；直接符合框架输入：不符合；原生 UI 与导航骨架：适配后可生成；完整业务路由：尚不充分。**
