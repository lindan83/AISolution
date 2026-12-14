# 尼日 PRD 精简版

由最新版完整 PRD 精简，仅覆盖新工作区当前正式批准的 **14 项、53 个状态**。保留这些页面／组件的内容、交互及相关流程，不包含未批准页面的详细需求。

**本轮交互补充状态**：以下规范已由用户逐项确认；选择回填、OTP Toast 与资料页按钮行为尚未应用到现有 HTML。14 项／53 状态仍是批准视觉参考基线，不代表新增交互已实现或 UI 已重新批准。

目标市场：Nigeria；界面语言：English；应用名称：Xtingo Credit。页面与组件使用现行 h/o 编号。

## 1. 当前范围

| 页面／组件编号 | 内容 | 已批准状态数 |
| --- | --- | ---: |
| h001-splash-default | 启动页 | 1 |
| h002-permission-all-states | 权限说明页 | 2 |
| h003-phone-number-all-states | 手机号输入页 | 6 |
| h004-otp-verification-all-states | OTP 验证页 | 10 |
| o005-permission-exit-retention-open | 权限说明页退出挽留弹窗 | 1 |
| o006-splash-version-update-all-states | 版本更新弹窗 | 2 |
| h007-home-all-states | 首页 | 10 |
| o008-home-loan-confirmation-all-states | 贷款确认／权限声明弹窗 | 2 |
| o009-home-permission-settings-open | 权限设置引导弹窗 | 1 |
| o010-home-gps-prompt-all-states | GPS 提示及取消反馈 | 2 |
| h011-supplement-info-all-states | 基本资料填写页及选择弹窗 | 13 |
| o012-supplement-info-exit-retention-open | 资料填写退出挽留弹窗 | 1 |
| h028-repayment-list-default | 还款列表页 | 1 |
| h043-personal-center-default | 个人中心页 | 1 |

范围按正式批准稿中的状态确定，all-states 不代表完整 PRD 中所有业务状态均已批准。以下系统权限、验证码服务、业务提交和跨页跳转是流程说明，不代表本地预览已接入相应服务。

## 2. 相关流程

### 2.1 启动与登录

1. 启动 h001-splash-default。配置了版本更新时，先展示 o006-splash-version-update-all-states；未配置、更新检查失败或关闭可关闭的更新弹窗后，继续启动判断。更新检查失败不阻塞启动，不新增错误页面。
2. 已登录：进入 h007-home-all-states。
3. 未登录且本地记录尚未完成权限说明页跳转：进入 h002-permission-all-states；已完成该跳转：直接进入 h003-phone-number-all-states。权限页中途强制退出不写完成记录；无论同意或拒绝，完成到手机号页的跳转后才记录完成，后续启动不再进入权限页。不以“曾打开 App”替代该标记。
4. 权限页选择 Agree 或 Disagree 后进入手机号页；Agree 需等待系统权限决定。手机号提交通过后进入 h004-otp-verification-all-states。
5. OTP 验证通过：新用户进入 h011-supplement-info-all-states；已有用户进入首页。资料页所有必填项完成后，Next Step 直接进入 h007-home-all-states，当前流程跳过绑定收款银行账户，不生成该未批准页面。

### 2.2 首页与授权

- 首页依贷款状态显示 Check my credit、Apply 或处理中／拒绝状态。
- 权限确认使用 o008-home-loan-confirmation-all-states；拒绝权限两次后使用 o009-home-permission-settings-open；需要开启定位开关时使用 o010-home-gps-prompt-all-states。
- 取消弹窗返回首页；GPS 取消后显示原提示。系统设置的实际结果不能从本地预览推断。

### 2.3 返回与退出挽留

- 权限页返回 → o005-permission-exit-retention-open：Continue 留在权限页，关闭按钮退出 App。
- 资料页返回的业务目标 → o012-supplement-info-exit-retention-open：Continue 留在表单，关闭请求返回上一页。当前资料输入／选择演示不等同于已接通跨页返回流程。

### 2.4 三个主导航页

Apply → h007-home-all-states；Repay → h028-repayment-list-default；Personal → h043-personal-center-default。当前页导航呈选中外观。

还款详情、展期、反馈、账户等未批准目标，仅作为这些已批准页面中的入口保留；不描述目标页内容，也不拼接成已交付的完整业务闭环。

## 3. 页面内容与交互

### h001-splash-default｜启动页

**内容**：应用 Logo、应用名称 Xtingo Credit；无操作按钮。

**交互**：按第 2.1 节判断更新、登录及权限说明页是否已完成跳转。

**状态**：`default`。

### h002-permission-all-states｜权限说明页

**内容**：返回按钮、`Permission`；独立滚动的权限说明区域，包含 `SMS permission`、`SMS data to confirm your eligibility for a loan.`；底部提示 `Swipe down to the bottom of page`，按钮 `Disagree`、`Agree`。

**交互**：说明区滚动到底才启用 Agree，向上滚动、未处于底部时再次禁用；底部提示与操作始终可见。Agree 请求 SMS 权限，系统决定后进入手机号页；Disagree 不请求权限、直接进入手机号页。返回打开 o005-permission-exit-retention-open，不直接离开本页。

**状态**：`default`（说明顶部、Agree 禁用）、`scrolled`（说明底部、Agree 可用）。不将未批准的加载过渡列为已交付状态。

### h003-phone-number-all-states｜手机号输入页

**内容**：`Wellcome to Xtingo Credit`、`Enter your phone number`；手机号区域、不可编辑的 `+234`、`Enter 11-digits number` 提示、`X/11` 计数、清除入口、`Next step` 按钮及数字输入外观。

**交互／规则**：客户端仅校验 11 位纯数字，最多 11 位；计数实时更新，不足 11 位禁用 Next step。清除后恢复 `0/11` 和禁用按钮，不增加号段校验。提交期间避免重复触发；手机号确认成功即进入 OTP 页，再请求首个短信验证码。手机号确认失败保留号码，服务失败文案仍待确认；不把验证码发送失败当作手机号确认失败。

**状态**：`default`、`filled`、`focused`、`formatError`、`submitFailure`、`submitting`。

### h004-otp-verification-all-states｜OTP 验证页

**内容**：

- 返回按钮、`Enter OTP`、`Verification OTP` 四格数字输入、`Enter 4-dights OTP` 提示。
- 注册说明 `You're creating a new account.`；登录说明 `Please enter otp to login in.`。
- 短信说明 `Please enter the OTP we sent to {手机号} through SMS.`；切换入口 `No SMS received? Try to via voice call`。
- 语音说明 `Please enter the OTP we sent to {手机号} through voice.`；切换入口 `No voice call received? Try to via SMS`。
- 重发 `Resend in {倒计时}`／`Resend`；错误 `Incorrect OTP`。

**交互／规则**：仅输入 4 位数字、支持短信回填；第 4 位输入后自动验证，不增加提交按钮；下一空格呈蓝色输入提示。验证通过后新用户进入资料页，已有用户进入首页，不增加资料完整度分流。

进入 OTP 页后请求初始短信；切换短信／语音后立即请求对应渠道验证码，不等待 Resend。每次对应验证码发送成功后重新开始 60 秒倒计时；倒计时内 Resend 禁用，结束后通过当前渠道重发。发送中 Toast：`You have sent too many sms codes today`；发送失败 Toast：`Frequent requests, please wait a minute`。严格使用用户指定的触发与文案，不根据文案含义自行改成限频拦截。发送失败留在 OTP 页；失败后的倒计时／Resend 可用性，以及 Toast 时长／展示策略仍待确认。验证码错误在格子下方显示；返回手机号页。

**状态**：`smsLogin`、`smsRegister`、`voice`、`entering`、`cooldown`、`resendReady`、`codeError`、`sending`、`sendFailure`、`verifying`。现有 sending／sendFailure HTML 仅作批准视觉参考；本轮发送反馈明确使用 Toast，尚未改造 HTML，不额外创建状态编号或推断真实发送结果。

### o005-permission-exit-retention-open｜权限退出挽留

**内容**：权限页底图与遮罩；白色圆角卡片、标题 `Confirm to leave？`、正文 `Register before money is gone! Act fast!`、深色全圆角 `Continue` 按钮；卡片外下方关闭按钮。

**交互**：权限页返回触发；Continue 关闭并留在权限页，关闭按钮退出 App。

**状态**：`exitRetention`。

### o006-splash-version-update-all-states｜版本更新

**内容**：启动页底图与遮罩；`Update {版本号}`、更新说明、`Update`，以及有／无关闭按钮两种外观。保留 o005-permission-exit-retention-open 的弹窗样式，版本更新文案与启动底图保持各自内容。

**交互**：按启动配置展示。Update 请求打开配置的 Google Play 应用详情，不编造包名或商店地址；可关闭时，关闭后继续原启动判断。无关闭按钮时不提供关闭操作，不据此推断强制更新或从商店返回后的规则。

**状态**：`updateClosable`、`updateNoClose`。

### h007-home-all-states｜首页

**公共内容**：品牌信息、贷款状态卡、授权／操作区域、待还摘要、反馈 Banner、Apply／Repay／Personal 底部导航。

| 当前状态 | 贷款卡与操作 |
| --- | --- |
| 未授信 | `Loan amount up to`、展示额度、`Check my credit`、`Please subject to the actual result` |
| 已授信 | `Available amount`、可用额度、`Apply` |
| 信审处理中 | `Loan amount`、`Loan installment`、`Total loan days`、`Reviewing` |
| 放款处理中 | `Loan amount`、`Loan installment`、`Total loan days`、`Disbursing` |
| 信审拒绝 | `Unfortunately`、`Try again later`、`Your application was not approved. Sign up later. Please try again later` |

授权复选框显示 `Accepted the authorization statement.`，保留已勾选／未勾选外观。

**待还摘要**：`Total Due Amount`、金额、`The nearest due date is {yyyy-mm-dd}`、Repay 入口；无待还订单时显示插画和 `No orders requiring payment`。

**反馈 Banner**：`Xtingo Credit values your feedback!`；`Share your thoughts, complaints, or suggestions to help improve.`。

**交互／反馈**：

- 授权勾选外观可切换；贷款操作依状态触发，不因点击就判定授信或放款成功。
- 权限／GPS 反馈使用已批准弹窗；底部导航对应三个已批准主页面。待还账单与反馈入口保留，目标页不在本精简版范围内。
- 顶部下拉刷新显示浮出的 `↑ Loading`，不挤动正文。
- 更新失败 `Failed to update value. Reload the page or request verification.`；连续返回退出提示 `Press again to exit the program`。

**状态**：`uncredited`、`credited`、`consentUnchecked`、`reviewing`、`disbursing`、`declined`、`noOrders`、`pullRefresh`、`updateFailure`、`exitToast`。

### o008-home-loan-confirmation-all-states｜贷款确认／权限声明

**内容**：首页底图及遮罩、`Loan confirmation`、`Please agree with permission to get the credit`；SMS、Location、Applist、Device & Network Info 权限说明：

- `To analyze filtered messages for credit evaluation and fraud prevention`
- `Get a rough location to avoid fraud risks`
- `Scans financial apps to identify potential risks`
- `Detects abnormal activity and secures transactions`

Fast Offer 正文保留：

> You agree to have a loan plan tailored to your credit history. For outstanding users, no approval is required and funds will be disbursed automatically. You can view the full repayment plan on the repayment page. If the plan does not meet your needs, don't worry—simply repay within the 24 hours to avoid any interest or fees.

底部按钮 `Disagree`、`Agree`；校验反馈 `Please agree permissions to get the credit`。

**交互**：正文在弹窗内滚动，操作栏固定。Disagree 关闭并留在首页；Agree 进入权限确认，校验未通过显示原提示。拒绝两次与 GPS 开关问题使用下列已批准弹窗，不假定系统权限已获准。

**状态**：`default`、`permissionValidation`。

### o009-home-permission-settings-open｜权限设置引导

**内容**：`Please set permissions to apply`、`For the success of the loan, set the permissions for the app`；引导进入手机设置、找到 Xtingo Credit 并开启权限，包含 `Read sms`、`Read location`；按钮 `Cancel`、`Setting`。

**交互**：请求权限被拒绝两次后展示。Cancel 关闭并返回首页；Setting 请求打开系统设置。返回后的重新检查时机不在当前已确认规则中。

**状态**：`permissionDeniedTwice`。

### o010-home-gps-prompt-all-states｜GPS 提示

**内容**：`Please turn on the location switch in your phone settings`、`Cancel`、`Setting`；取消后提示 `Sorry，Only open gps can apply`。

**交互**：Cancel 关闭弹窗，在首页底图上展示取消反馈；Setting 请求进入系统设置，不推断设置是否成功。

**状态**：`gpsPrompt`、`gpsCancelled`。

### h011-supplement-info-all-states｜基本资料填写

**内容**：返回入口、`Supplement info`、准确填写资料说明、个人／工作／家庭信息分组、两个紧急联系人、`Next Step` 及提交提示。

| 分组 | 字段 | 类型／规则 |
| --- | --- | --- |
| Personal Information | First name、Last name | 必填文本 |
| Personal Information | Middle name (Optional) | 选填文本 |
| Personal Information | Date of birth、Gender、Education Degree | 必填选择项 |
| Personal Information | BVN | 必填文本；本轮不做位数／格式校验 |
| Personal Information | NIN (Optional) | 选填文本；本轮不做位数／格式校验 |
| Working Information | Work status、Monthly Income | 必填选择项 |
| Family Information／居住信息 | Region、City | 必填选择项 |
| 1st Emergency Contact | Name、Phone number、Relationship | 必填；姓名输入、手机号输入、关系选择；区号 +234 |
| 2nd Emergency Contact | Name、Phone number、Relationship | 必填；姓名输入、手机号输入、关系选择；区号 +234 |

**九个填写项：沿用批准编辑外观，本轮确认以下行为**：

- First name、Middle name、Last name、BVN、NIN，以及两位联系人的 Name、Phone number 支持本地纯文本编辑；+234 不可编辑。
- 空框显示原 Hint；聚焦显示蓝色描边，原生蓝色光标在 Hint 前；首字符输入后隐藏 Hint，清空后恢复。失焦保留本地输入并恢复原普通／错误边框。
- Hint 不属于输入内容；Enter 不插入换行或提交。NIN 原本无 Hint，不补造文案；实际输入时不叠加静态光标。

**九类选择入口：本轮确认回填规则，HTML 尚未更新**：

- Date of birth、Gender、Education Degree、Work status、Monthly Income、Region、City、两位联系人的 Relationship 均可点击整行打开。
- 日期使用年／月／日滚轮，其余复用原 Work status 单选弹窗；保留滚动、点选、吸附，选中项蓝色加粗，其余灰色常规字重。
- 键盘支持方向键、Home／End；关闭按钮、遮罩、Confirm、Esc 可关闭；弹窗内焦点循环，关闭后返回触发字段。
- 滚动／点选先改变弹窗内待选值；**Confirm 确认选择后回填对应字段值和显示文字，并关闭弹窗**。关闭按钮、遮罩或 Esc 只取消，不提交本次待选值，保留已有字段值和输入。现有批准 HTML 仍是不回填版本，本轮规范不能视作已实现。

**选择数据与联动**：

- 字段、Hint、选项来自 `inputs/尼日利亚kyc.csv`，保留原文和不同联系人的枚举差异。Work status 保留全部 33 项。
- Monthly Income 使用 CSV 的 2026 年 3.0 版本：`0-70,000 NGN`、`70,000-150,000 NGN`、`150,000-300,000 NGN`、`300,000-500,000 NGN`、`500,000-1,000,000 NGN`、`Above 1,000,000 NGN`。
- 第一联系人关系：`parent`、`spouse`、`children`、`sibili`、`colleague`；第二联系人关系：`parent`、`spouse`、`children`、`sibiling`、`friend`、`colleague`。
- Region／City 使用 `inputs/省市区映射关系表 - 尼日利亚.csv` 的 37 个地区、622 个城市，以 province_id／city_id 关联，说明行不作选项。
- Region 的 Confirm 回填地区，并更新 City 的筛选上下文；取消不写回。地区改变后，已有 City 是否清空／保留尚待确认，不擅自增加联动校验。
- 现有 HTML 的 City 预览使用临时地区、可匹配的示例地区或 Abia 兜底；该兜底仅供旧预览，不作为新业务字段默认值。新规范按已确认 Region 筛选并在 Confirm 后回填 City；未选 Region 时 City 的新交互方式尚待确认。
- 日期选项仍按 CSV 的当前年减 70 至减 18，当前批准预览为 1956—2008；年月变化同步有效日期并处理闰年；已有日期打开时对齐对应位置。Confirm 回填所选 yyyy-mm-dd 日期；不额外增加年龄或业务校验。

**Next Step：本轮确认规则**：按钮始终可用。仅判断所有必填输入非空、必填选择已有确认值；Middle name、NIN 不参与，不做 BVN／NIN／联系人位数、格式、去重或服务校验。必填项未完成时，点击留在本页并提示缺失的必填项，保留所有输入；所有缺失项统一使用批准 h11「4 · 字段校验错误」（fieldError）的字段错误外观，在对应字段下方显示 `Please input the correct information`；按批准表单的页面顺序自动滚动定位第一个缺失必填项，使字段和错误提示可见。保留实际表单数据，不加载静态错误快照覆盖输入；复用样式不代表恢复格式／号码重复校验。全部必填项完成后，点击直接进入 h007-home-all-states，跳过绑定收款账户，不等待资料提交服务结果。该规则尚未在现有批准 HTML 实现。

**状态**：`default`、`filled`、`active`、`fieldError`、`selectorOpen`、`dateOpen`、`genderOpen`、`educationOpen`、`incomeOpen`、`regionOpen`、`cityOpen`、`firstRelationshipOpen`、`secondRelationshipOpen`。

### o012-supplement-info-exit-retention-open｜资料填写退出挽留

**内容**：资料表单底图及遮罩；`Hold on!`、`You’re just steps away from getting your loan. Complete a few more details, and you're good to go!`，Continue 按钮与关闭入口。

**交互**：Continue 关闭并继续填写；关闭入口请求返回上一页。此项只覆盖挽留弹窗，不包含下一步目标页面。

**状态**：`retentionOpen`。

### h028-repayment-list-default｜还款列表

**内容**：`Repayment List`、展期 Banner、安全提示、普通／逾期账单卡和底部三项导航。

- 账单包含 `Amount Due`、金额、期次、到期日期或 `Overdue {天数} days`，保留 `Repay`、`Extend` 入口。
- 当前示例：普通账单 ₦ 12,400、1st、2026-12-12；逾期账单 ₦ 10,800、2nd、Overdue 3 days。示例不代表真实订单。
- Banner：`Is your loan about to expire? Learn more about loan extensions right now!`。
- 安全提示：`For secure and timely processing, make repayments only through the app or an official company-named account.`。
- 非卡支付提示：`Non-card payments are applied by due-date priority.`。

**相关交互**：底部导航对应三个已批准主页面。Repay、Extend 和 Banner 保留还款／展期入口语义；目标页不在本精简版范围内，不表述为已实现支付或展期。

**状态**：`default`（同页展示普通及逾期示例账单）。未将列表的无账单／No Repayment 外观及其空状态插画列入当前批准状态。

### h043-personal-center-default｜个人中心

**内容**：头像、`Hello Ada`、脱敏手机号示例 `080 •••• ••••`，手机号旁箭头作为个人信息入口；快捷入口 `Borrow history`、`Transactions`；列表入口 `Coupon`、`Feed back`、`Bank account`、`Bank card`、`Privacy Policy`、`Setting`、`About us`；固定底部 Apply／Repay／Personal 导航，Personal 选中。

**交互／滚动**：保留个人信息、交易、账户与支持入口，未批准目标页不展开，单页预览只记录其导航意图。保留正常原生手势、滚轮及反向滚动，不取消输入事件来锁住内容。蓝色渐变只铺设在上方账户／快捷入口区域，延伸到白色列表顶部圆角终点；页面底层和下方露出区域保持白色，滑动时不露出蓝色背景。正常滚动到底时 About us 距固定底部导航 16px，导航不随内容滚动。

**状态**：`default`。

## 4. 本范围内的共通约束

- 金额使用 ₦；日期使用 yyyy-mm-dd；手机号区号 +234，敏感号码按页面既有脱敏形式展示。
- 动态占位符只用于 PRD 说明，实际界面使用具体示例或业务值；保留原英文文案及拼写，不因精简改写 UI。
- 弹窗保留所属页面底图和遮罩；状态、弹窗不新增业务编号。输入、选择、错误、Toast 等只按上述批准状态描述。
- 处理中／拒绝／校验反馈和导航入口不等于服务结果已经发生，不据预览补造审批、放款、支付、权限或持久化规则。
- 本轮仅补充用户明确确认的交互规范，不增加页面或批准状态，不覆盖批准 HTML；完整 PRD 中其他未批准需求仍需后续确认。
