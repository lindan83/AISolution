# 尼日小贷APP完整PRD

> **文档用途**：用于 `UI/UX` 页面设计、组件状态整理与设计交付核对。  
> **适用范围**：移动端贷款应用的页面、弹窗和可见反馈。  
> **目标市场**：`Nigeria`。  
> **展示语言**：`English`；保留既有页面文案。  
> **内容范围**：包含页面元素、字段、文案、可见状态与用户可观察的交互；后端审批、支付、权限校验及真实跳转结果不由设计预览决定。

---

## 1. 产品概述

### 1.1 产品目标

覆盖注册登录、权限说明、资料填写、银行账户绑定、授信与申贷、还款、展期、个人账户管理、用户反馈及账户注销所需的 `UI` 内容。

### 1.2 动态内容占位符

| 变量 | 含义 | 展示形式 |
| --- | --- | --- |
| `{App名称}` | 应用名称 | 品牌文字 |
| `{Logo}` | 应用 `Logo` | 品牌图形 |
| `{手机号}` | 手机号码 | 尼日区号 +234；账号展示形式按具体页面 |
| `{贷款金额}`／`{可用额度}` | 借款金额或可借额度 | `₦ {金额}` |
| `{到账金额}` | 实际到账金额 | `₦ {金额}` |
| `{还款金额}`／`{待还金额}` | 应还金额 | `₦ {金额}` |
| `{费用金额}`／`{罚息金额}` | 费用及罚息 | `₦ {金额}` |
| `{期数}`／`{天数}` | 借款期次或期限 | `Installment(s)`、`Days` |
| `{银行账户后四位}`／`{后四位}` | 脱敏账户尾号 | `**** {后四位}` |
| `{展期费用}`／`{展期天数}` | 展期内容 | `₦ {费用}`、`{天数} days` |
| `{优惠券金额}`／`{减息比例}` | 优惠券面值 | `₦ {金额}`、`{比例} Interest` |
| `{免息小时数}`／`{倒计时}` | 免息时段或剩余时间 | `hours`、`hh:mm:ss` |
| `{版本号}`／`{更新说明}` | 版本更新内容 | 版本号与说明文字 |
| `{客服电话}` | 客服联系号码 | 电话号码 |

**日期格式**：全文统一使用 `yyyy-mm-dd`；包含时间的内容使用 `yyyy-mm-dd HH:mm:ss`。

**`UI` 展示要求**：占位符仅用于说明动态内容，`UI` 不得直接显示 `{App名称}`、`{金额}` 等占位符，必须设置并展示对应的实际值；设计稿使用具体示例值。

---

## 2. 功能框架与核心用户路径

### 2.1 功能框架

```text
启动与登录注册
├── 启动页（h001-splash-default）
│   └── 版本更新弹窗（o006-splash-version-update-all-states）
├── 权限说明页（h002-permission-all-states）
│   └── 退出挽留弹窗（o005-permission-exit-retention-open）
├── 手机号输入
└── OTP 验证（短信／语音）

资料填写与收款账户
├── 基本资料填写
│   ├── 个人信息
│   ├── 工作信息
│   └── 家庭信息
│       ├── 居住信息
│       ├── 第一紧急联系人
│       └── 第二紧急联系人
├── 资料填写挽留弹窗
└── 绑定收款银行账户

首页与授信
├── 首页（h007-home-all-states）
│   ├── 公共区域（Apply／Repay／Personal、待还款摘要）
│   ├── 状态卡片（待申请／信审处理中／放款处理中／信审拒绝）
├── 权限声明／贷款确认弹窗（o008-home-loan-confirmation-all-states）
│   ├── 权限设置引导弹窗（o009-home-permission-settings-open）
│   └── GPS 提示弹窗（o010-home-gps-prompt-all-states）
├── 授信准备／倒计时
└── 授信拒绝

贷款申请
├── 贷款申请页
│   ├── 金额与期限选择
│   ├── 到账金额与还款计划详情
│   ├── 收款账户选择
│   ├── 申贷优惠券选择
│   └── 申贷挽留弹窗
└── 申请与放款状态
    ├── 提交成功／信审处理中
    ├── 信审拒绝
    ├── 自动申贷成功
    └── 放款处理中

还款
├── 还款列表
├── 还款页
│   ├── 还款详情与分期明细
│   ├── 还款金额编辑
│   ├── 还款优惠券选择
│   ├── 限时免息弹窗
│   └── 展期引导弹窗
├── 还款方式
│   ├── 非银行卡还款确认
│   ├── 银行转账
│   └── USSD 还款
├── 还款处理中
└── 展期
    ├── 展期说明
    ├── 展期详情／试算
    ├── 展期协议确认
    └── 展期／还款处理中提示

个人中心与账户管理
├── 个人中心与个人信息
├── 借款历史与贷款详情
├── 交易流水与交易详情
├── 银行账户列表
├── 银行卡列表与绑卡
│   ├── 绑定还款卡
│   ├── PIN／手机号／OTP 验证
│   └── 还款卡验证中弹层
├── 优惠券列表
├── 用户反馈
│   ├── 用户反馈
│   └── 反馈记录与客服回复
├── 关于我们与客服联系信息
└── 设置
    ├── 退出登录
    └── 账户注销
        ├── 注销提醒（App 内／站外）
        ├── 账户验证（App 内／站外图形验证码）
        ├── 注销确认
        └── 注销失败（站外 H5）
```

### 2.2 核心用户路径

| 场景 | 用户路径 |
| --- | --- |
| 首次使用 | 启动页（按配置先展示 o006-splash-version-update-all-states 更新弹窗）→ 权限说明页（返回时展示 o005-permission-exit-retention-open）→ 手机号输入页 → OTP 验证页 → 基本资料填写页 → 绑定收款银行账户页 → 首页 |
| 已注册用户 | 启动检查更新后，已登录用户进入首页；未登录且已从权限说明页完成跳转的用户进入手机号输入页 → OTP 验证页 → 首页 |
| 贷款 | 首页 → 权限声明／贷款确认弹窗 → 授信准备页 → 贷款申请页 → 申请状态页 → 首页；自动申贷展示自动申贷成功页 |
| 还款 | 首页 → 还款列表页 → 还款页 → 还款方式页 → 对应支付页面／还款处理中页 → 首页；展期入口归入还款流程 |
| 其他功能 | 首页 → 个人中心 → 个人信息、借款历史、交易流水、银行账户、银行卡、优惠券、用户反馈、关于我们或设置；账户注销与退出登录位于设置中 |

---

## 3. 全局 UI 规则

### 3.1 导航与页面结构

- 首页底部导航为 `Apply`、`Repay`、`Personal`。
- 返回按钮、关闭按钮及主操作以各页面规格中的内容为准。
- 首页使用统一页面结构，各贷款状态作为同一页面的状态变体；公共待还款模块保留有订单与无订单的展示。

### 3.2 表单与选择组件

- 字段标题、`Hint`、位数提示和可选标识分别呈现。
- 输入错误高亮、错误说明及按钮禁用／可用外观按对应页面列出的状态绘制。
- 选择类内容保留选中、未选中及不可用外观；金额滚轮、账户选择和优惠券选择分别设计。
- 资料填写为一个页面内的个人、工作、家庭信息分组；紧急联系人归入家庭信息，不拆分为独立分组或额外步骤页。

### 3.3 通用反馈组件

页面规格按“页面内容”“加载／刷新状态`”“Toast` 提示”“校验／操作反馈”“字段错误状态”“空状态”和“关联弹窗”等区块分别描述。页面内容只列实际布局中的元素与常驻文案；其余区块是独立反馈或状态设计，不应全部平铺到默认页面。

同一 `Banner` 的标题、正文与其他元素归为一个组件。页面内的费用说明、安全说明、日期状态和按钮文案仍属于对应页面或组件；气泡提示单列。独立的处理中页面及验证弹层仍展示自身的动画与说明。

| 组件 | 已有内容 |
| --- | --- |
| 弹窗／弹层 | 授权、权限引导、`GPS`、更新、挽留、协议和确认内容 |
| 选择／详情弹窗 | 金额、期限、账户、还款计划与优惠券 |
| `Toast` | `OTP`、`GPS`、优惠券、银行卡验证、反馈提交、版本与处理中提示；首页退出提示使用 `Toast` |
| 一般校验／操作反馈 | 手机号、授权、联系人、限时免息操作、必填项与注销验证提示 |
| 加载／刷新状态 | 首页顶部下拉刷新 `Loading`、权限页加载过渡；独立处理页面及验证弹层保留各自动画 |
| 字段错误状态 | 表单错误高亮、字段说明与还款金额输入错误 |
| 空状态 | `No Repayment`、`No data`、优惠券及反馈记录空提示 |

### 3.4 金额与敏感信息

- 金额使用 `₦` 或现有明确标注的 `NGN`。
- 非编辑页面的银行账户与银行卡号展示末四位；各页面其他账号形式保留其具体说明。
- 还款计划按期次展示日期、金额、本金和利息；罚息与费用按具体字段区分。

### 3.5 状态覆盖

所有空状态均需设计空状态插画，并与对应文案组合展示。列表与弹窗的插画位于其内容区域；首页无待还订单的插画位于待还款模块内。

各页面的“需设计状态”仅归纳已有内容，不额外增加业务规则、跳转条件或不存在的结果页。第 4 章“交互补充”依据第 7 章映射的已批准 Screen Layout 与可见效果；无已批准设计或仅有预览行为时明确标注待确认，不把旧版 screenId 中的历史 P 编号当成当前 PRD 编号。

---

## 4. 页面设计规格

本节按业务流程分组；部分弹窗及子流程写在所属主页面内，因此不是每个 P 编号都有独立四级标题。完整、按编号排序的需求清单与当前设计 screenId 映射见第 7 节。

### 4.1 启动与登录注册（h001-splash-default、h002-permission-all-states、h003-phone-number-all-states、h004-otp-verification-all-states、o005-permission-exit-retention-open、o006-splash-version-update-all-states）

#### h001-splash-default｜启动页

**页面目的**：展示应用品牌并呈现启动过渡；o006-splash-version-update-all-states 版本更新弹窗作为 h001-splash-default 的内嵌弹层。

**页面内容**：

- `App Logo`。
- `App` 名称：`{App名称}`。

**交互补充**：

- 启动时先判断是否配置 o006-splash-version-update-all-states 更新弹窗：若有配置，先展示更新弹窗；若无配置，或用户关闭更新弹窗，继续执行同一后续判断。
- 后续先判断是否已登录：已登录进入 h007-home-all-states 首页；未登录则判断此前是否已从 h002-permission-all-states 权限说明页完成跳转：未完成进入 h002-permission-all-states，已完成进入 h003-phone-number-all-states 手机号输入页。启动页本身无操作按钮。

**需设计状态**：默认启动状态；按配置有／无 o006-splash-version-update-all-states 更新弹窗；弹窗关闭后的登录／权限跳转分支。

---

#### h002-permission-all-states｜权限说明页

**页面标题**：`Permission`。

**页面目的**：展示权限说明和用户选择；o005-permission-exit-retention-open 退出挽留弹窗作为 h002-permission-all-states 的内嵌弹层。

**页面内容**：

- 返回按钮。
- 标题：`Permission`。
- 权限说明正文：长文区域，可纵向滚动。
- 底部按钮：`Disagree`、`Agree`。

**加载与过渡状态**：

- 加载过渡状态：`Loading`。

**交互补充**：

- 权限说明区独立滚动到底才启用 `Agree`，上滚未到底重新禁用；底部提示及两个操作始终可见。点击 `Agree` 请求 SMS 权限，系统决定后进入 h003-phone-number-all-states；`Disagree` 不请求权限直接进入 h003-phone-number-all-states。完成从权限说明页到 h003-phone-number-all-states 的跳转后，启动页的“已从权限页完成跳转”判断结果为是。
- 点击页面返回按钮展示内嵌 o005-permission-exit-retention-open 挽留弹窗，不直接返回上一页；在 o005-permission-exit-retention-open 中选择关闭退出 App，选择 `Continue` 关闭弹窗并留在 h002-permission-all-states。

**需设计状态**：正文默认展示、长文纵向滚动、加载过渡；`Agree` 按钮可用与禁用外观；返回时 o005-permission-exit-retention-open 挽留弹窗遮罩。

---

#### h003-phone-number-all-states｜输入手机号页

**页面目的**：展示手机号填写区域及号码错误反馈。

**页面内容**：

- 欢迎标题：`Wellcome to {App名称}`。
- 说明：`Enter your phone number`。
- 手机号输入框：`Phone number`。
- 区号：+234。
- 占位文案：`Enter 11-digits number`。
- 字数提示：`X/11`。
- 主按钮：`Next step`。
- 按钮禁用、可用外观。
- 数字键盘。

**校验反馈**：

- 错误提示：`Mobile format error`。

**交互补充**：

- 仅收数字，最多 11 位，实时更新 `X/11`，不足 11 位禁用 `Next step`；清除后恢复 `0/11`。提交成功进入 h004-otp-verification-all-states，号码格式不符显示原有错误；提交期间不重复触发。

**需设计状态**：空输入、已输入、按钮禁用／可用、格式错误。

---

#### h004-otp-verification-all-states｜OTP 验证页

**页面标题**：`Enter OTP`。

**页面目的**：展示验证码填写、短信／语音说明及重发状态。

**页面内容**：

- 返回按钮。
- 标题：`Enter OTP`。
- 注册副标题：`You're creating a new account.`
- 登录副标题：`Please enter otp to login in.`
- 短信验证码状态文案：
  - `Please enter the OTP we sent to {手机号} through SMS.`
  - `No SMS received? Try to via voice call`
- 语音验证码状态文案：
  - `Please enter the OTP we sent to {手机号} through voice.`
  - `No voice call received? Try to via SMS`
- 4 位验证码输入框：`Verification OTP`。
- 占位文案：`Enter 4-dights OTP`。
- 重发按钮状态：`Resend in {倒计时}`、`Resend`。

**`Toast` 提示**：

- 错误提示：`Incorrect OTP`。

**交互补充**：

- 按短信／语音渠道切换说明并请求对应验证码；四格仅输入数字、支持短信回填，满 4 位自动验证，错误在格子下方显示而非增加提交按钮。`Resend` 在 60 秒倒计时内禁用，结束后按当前渠道重发；返回 h003-phone-number-all-states。

**需设计状态**：登录／注册说明、短信／语音说明、输入中、倒计时、可重发、验证码错误。

---

#### o005-permission-exit-retention-open｜权限说明页退出挽留弹窗

**页面标题**：`Confirm to leave？`

**页面内容**：

- 关闭按钮。
- 标题：`Confirm to leave？`
- 正文：`Register before money is gone! Act fast!`
- 按钮：`Continue`。

**交互补充**：

- 点击 h002-permission-all-states 权限说明页返回按钮触发；点击弹窗关闭按钮退出 App，点击 `Continue` 关闭弹窗并停留在 h002-permission-all-states。

**样式参照**：复用资料填写模块退出挽留弹窗的白色圆角卡片、居中标题与正文、深色全圆角 Continue 按钮；关闭按钮位于卡片外下方。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

#### o006-splash-version-update-all-states｜版本更新弹窗

**页面标题**：`Update {版本号}`。

**页面内容**：

- 标题：`Update {版本号}`。
- 正文：`{更新说明}`。
- 更新按钮：`Update`。
- 关闭按钮；另有不显示关闭按钮的外观。

**交互补充**：

- h001-splash-default 启动时若配置了更新弹窗，先展示 o006-splash-version-update-all-states；没有配置则直接走 h001-splash-default 的登录与权限判断。点击 `Update` 跳转至该 App 的 Google Play 商店详情。
- 有关闭按钮时，点击关闭弹窗并继续执行 h001-splash-default 的后续判断：已登录进 h007-home-all-states，未登录且未完成 h002-permission-all-states 跳转进 h002-permission-all-states，未登录且已完成 h002-permission-all-states 跳转进 h003-phone-number-all-states。无关闭按钮的外观不提供关闭操作；是否强制更新及从商店返回后的处理规则未提供，待确认。

**需设计状态**：有关闭按钮、无关闭按钮；弹窗背景遮罩。

---

### 4.2 首页与授权（h007-home-all-states、o008-home-loan-confirmation-all-states、o009-home-permission-settings-open、o010-home-gps-prompt-all-states）

#### h007-home-all-states｜首页

**页面目的**：以统一页面结构展示品牌、底部导航、贷款状态与待还款摘要。

**共通页面结构**：顶部品牌信息、贷款状态卡片、`Banner`、待还款模块与底部导航。

##### 公共区域

**页面内容**：

- `Logo`、`App` 名称。
- 贷款信息卡片。
- 用户反馈 `Banner`（一个完整组件）：
  - 标题：`{App名称} values your feedback!`
  - 正文：`Share your thoughts, complaints, or suggestions to help improve.`
- 底部导航：`Apply`、`Repay`、`Personal`。
- 待还款模块：
  - 标题：`Total Due Amount`。
  - 金额：`₦ {待还总金额}`。
  - 有待还订单提示：`The nearest due date is {yyyy-mm-dd}`。
  - 无待还订单提示：`No orders requiring payment`。
  - 无待还订单外观：待还款模块内展示空状态插画与提示文案。
  - 按钮：`Repay`。

**下拉刷新状态**：

- 常规向下滑动刷新时，页面顶部刷新区域显示 `Loading`；不作为页面正文平铺。

**`Toast` 提示**：

- 更新失败提示：`Failed to update value. Reload the page or request verification.`
- 退出提示：`Press again to exit the program`。

**交互补充**：

- 底部导航切换 h007-home-all-states／h028-repayment-list-default／h043-personal-center-default；待还账单 `Repay` 进入 h029-repayment-detail-all-states，反馈入口进入 h057-feedback-all-states。授权复选框可切换；额度卡的 `Check my credit`／`Apply` 依当前授信状态触发，不因点击即判授信成功。权限拒绝或 GPS 状态的弹窗反馈见 o008-home-loan-confirmation-all-states、o009-home-permission-settings-open、o010-home-gps-prompt-all-states。下拉刷新只在顶部浮出 `Loading` 不挤动正文；更新失败和连续返回退出分别显示原有 Toast。绑定收款账户成功后 o014-home-credit-preparation-countdown 以倒计时遮罩出现，正式时长取实际服务。

**需设计状态**：有待还订单、无待还订单、顶部下拉刷新、更新失败 `Toast`、退出提示 `Toast`；待还款模块空状态插画。

---

##### 状态：待申请／已授信未申请／已结清

**页面内容**：

- 未授信额度卡片：
  - `Loan amount up to ₦ {展示额度}`。
  - 按钮：`Check my credit`。
  - 提示：`Please subject to the actual result`。
- 已授信额度卡片：
  - `Available amount ₦ {可用额度}`。
  - 按钮：`Apply`。
- 授权复选框：`Accepted the authorization statement.`
- 复选框未选中、已选中外观。

**需设计状态**：未授信额度、已授信额度、授权未选中／已选中。

---

##### 状态：信审处理中

**页面内容**：

- `Loan amount ₦ {申贷金额}`。
- `Loan installment`：`{期数} Installment(s)`。
- `Total loan days`：`{总天数} Day(s)`。
- 状态按钮：`Reviewing`。
- 公共待还款模块。

**需设计状态**：`Reviewing`。

---

##### 状态：放款处理中

**页面内容**：

- `Loan amount ₦ {申贷金额}`。
- `Loan installment`：`{期数} Installment(s)`。
- `Total loan days`：`{总天数} Day(s)`。
- 状态按钮：`Disbursing`。
- 公共待还款模块。

**需设计状态**：`Disbursing`。

---

##### 状态：信审拒绝

**页面内容**：

- 状态文案：`Unfortunately`。
- 状态按钮：`Try again later`。
- 提示：`Your application was not approved. Sign up later. Please try again later`。
- 公共待还款模块。

**需设计状态**：`Try again later`。

---

#### o008-home-loan-confirmation-all-states｜权限声明／贷款确认弹窗

**弹窗组合**：o009-home-permission-settings-open 权限设置引导与 o010-home-gps-prompt-all-states GPS 提示归入本页面清单；h007-home-all-states 首页仅作为业务触发来源。

**页面标题**：`Loan confirmation`。

**页面内容**：

- 标题：`Loan confirmation`。
- 说明：`Please agree with permission to get the credit`。
- `SMS`：`To analyze filtered messages for credit evaluation and fraud prevention`。
- `Location`：`Get a rough location to avoid fraud risks`。
- `Applist`：`Scans financial apps to identify potential risks`。
- `Device & Network Info`：`Detects abnormal activity and secures transactions`。
- `Fast Offer`：`You agree to have a loan plan tailored to your credit history. For outstanding users, no approval is required and funds will be disbursed automatically. You can view the full repayment plan on the repayment page. If the plan does not meet your needs, don't worry—simply repay within the {免息小时数} hours to avoid any interest or fees.`
- 按钮：`Disagree`、`Agree`。

**校验反馈**：

- 提示：`Please agree permissions to get the credit`。

**交互补充**：

- 说明正文在弹窗内部滚动，操作栏不随正文滚动；`Disagree` 关闭留在 h007-home-all-states，`Agree` 进入权限确认；校验未通过时展示原有授权提示，不假定已取得系统权限。权限拒绝两次后的 o009-home-permission-settings-open 设置引导及 GPS 提示 o010-home-gps-prompt-all-states 均属于本弹窗组合，具体交互见下文。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

#### o009-home-permission-settings-open｜权限设置引导弹窗

**页面标题**：`Please set permissions to apply`。

**页面内容**：

- 标题：`Please set permissions to apply`。
- 说明：`For the success of the loan, set the permissions for the app`。
- 步骤：`Go to the phone settings page.`
- 步骤：`Find {App名称} in the application list.`
- 步骤：`Open these permissions for {App名称}.`
- 项目：`Read sms`、`Read location`。
- 按钮：`Cancel`、`Setting`。

**交互补充**：

- 用户两次拒绝权限后从 h007-home-all-states 触发，在 o008-home-loan-confirmation-all-states 弹窗组合中展示；点 `Cancel` 关闭弹窗并留在 h007-home-all-states，点 `Setting` 跳转至手机系统设置页面。未提供从系统设置返回后的重检时机，待确认。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

#### o010-home-gps-prompt-all-states｜GPS 提示弹窗

**页面内容**：

- 正文：`Please turn on the location switch in your phone settings`。
- 按钮：`Setting`、`Cancel`。

**`Toast` 提示**：

- 提示：`Sorry，Only open gps can apply`。

**交互补充**：

- 在 h007-home-all-states 需要提示开启 GPS 时，从 o008-home-loan-confirmation-all-states 弹窗组合展示。点 `Cancel` 关闭弹窗，留在 h007-home-all-states 并显示 Toast：`Sorry，Only open gps can apply`；点 `Setting` 跳转至手机系统设置页面。除需提示开启 GPS 外，具体触发检查节点及从设置返回后的重检规则未提供，待确认。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

### 4.3 资料填写与身份认证（h011-supplement-info-all-states、o012-supplement-info-exit-retention-open、h013-receiving-bank-account-all-states）

#### h011-supplement-info-all-states｜基本资料填写页

**页面标题**：`Supplement info`。

**页面目的**：展示个人信息、工作信息与家庭信息资料表单；紧急联系人包含在家庭信息中。

**页面内容**：

- 返回按钮。
- 标题：`Supplement info`。
- 表单分组：`Personal Information`、`Working Information`、`Family Information`。
- 家庭信息内包含居住信息、`1st Emergency Contact`、`2nd Emergency Contact`；额外联系人也在家庭信息下展示。
- 联系人手机号区号：+234。
- 添加联系人入口：`+ Add an emergency contact`。
- 额外联系人信息卡片及删除入口。
- 选填字段 `Middle name`、`NIN` 在标题后标注 `(Optional)`。
- 选择弹窗标题：对应字段名称。
- 按钮：`Next Step`。
- 按钮下提示：`Please ensure the information you’ve provided is correct and belongs to you, as any inaccuracies may impact your application outcome.`

**字段清单**：

| 分组 | 字段 | 必填 | 类型 | 展示内容与交互 |
| --- | --- | --- | --- | --- |
| `Personal Information` | `First name` | 是 | 填写项 | 文本输入。 |
| `Personal Information` | `Middle name (Optional)` | 否 | 填写项 | 文本输入，标题标注 `(Optional)`。 |
| `Personal Information` | `Last name` | 是 | 填写项 | 文本输入。 |
| `Personal Information` | `Date of birth` | 是 | 选择项 | 点击整行打开日期选择器 |
| `Personal Information` | `Gender` | 是 | 选择项 | 点击整行打开选项选择器。 |
| `Personal Information` | `Education Degree` | 是 | 选择项 | 点击整行打开选项选择器。 |
| `Personal Information` | `BVN` | 是 | 填写项 | 11 位纯数字输入。 |
| `Personal Information` | `NIN (Optional)` | 否 | 填写项 | 11 位纯数字输入，标题标注 `(Optional)`。 |
| `Working Information` | `Work status` | 是 | 选择项 | 点击整行打开选项选择器。 |
| `Working Information` | `Monthly Income` | 是 | 选择项 | 点击整行打开选项选择器 |
| `Family Information`／居住信息 | `Region` | 是 | 选择项 | 点击整行打开选项选择器 |
| `Family Information`／居住信息 | `City` | 是 | 选择项 | 点击整行打开选项选择器 |
| `Family Information`／`1st Emergency Contact` | `Name` | 是 | 填写项 | 姓名文本输入。 |
| `Family Information`／`1st Emergency Contact` | `Phone number` | 是 | 填写项 | 区号 +234，11 位数字输入。 |
| `Family Information`／`1st Emergency Contact` | `Relationship` | 是 | 选择项 | 点击整行打开选项选择器 |
| `Family Information`／`2nd Emergency Contact` | `Name` | 是 | 填写项 | 姓名文本输入。 |
| `Family Information`／`2nd Emergency Contact` | `Phone number` | 是 | 填写项 | 区号 +234，11 位数字输入。 |
| `Family Information`／`2nd Emergency Contact` | `Relationship` | 是 | 选择项 | 点击整行打开选项选择器 |

**字段交互与展示**：

- 填写项展示输入框及填写内容；选择项展示当前值或 `Hint`，点击整行打开选项选择器。
- 日期选择使用日期选择器；其余选择项使用单选列表，选择器标题与字段名称一致。
- 已填内容、选择结果、选填标识与字段错误状态分别设计。

**表单校验状态**：

- 表单错误高亮及错误说明区域。

**校验反馈**：

- `Toast`：`Please select the previous level first`。
- 联系人号码校验反馈：`Emergency contacts cannot be the same.`
- 联系人号码校验反馈：`Please select another contact.`

**交互补充｜本轮已批准的 h011-supplement-info-all-states 本地预览**：

本节适用于新工作区 `nigeria-loan-ui-redesign-v2` 的 h011-supplement-info-all-states 当前版本。只确认可见交互和视觉效果，不代表已接入后端服务、数据提交或跨页面流程；以下弹窗均属于 h011-supplement-info-all-states 状态，不新增 编号001—065的h/o条目 页面编号。

##### h011-supplement-info-all-states 输入框：default／active／已输入

- 适用全部 9 个填写项：First name、Middle name、Last name、BVN、NIN，以及两个紧急联系人的 Name 和 Phone number。+234 保留为不可编辑的区号展示。
- 空框未聚焦时展示原 `Hint`；点击输入框或通过键盘聚焦后，显示蓝色描边，**原生蓝色光标位于 Hint 最前面，并与提示文字垂直居中**。电话组合输入框的外描边同步变蓝。NIN 原本没有 Hint 时保持空白，不补造提示文案。
- Hint 是占位提示，不属于可编辑文本。输入首个字符后立即隐藏 Hint，只显示实际输入内容；光标按正常文本编辑行为跟随输入。支持本地纯文本编辑，不插入富文本；Enter 不产生换行或提交。
- 删除至内容为空后，恢复原 Hint；仍聚焦时光标回到 Hint 前。失焦时移除输入光标，保留本地输入内容，并恢复该状态原有的普通／错误边框。
- 空白、已填写、输入中、字段错误四个评审状态保留。输入中状态仍使用姓名 `Ada`、蓝色描边及原静态光标示例；用户实际编辑时改用原生光标，避免同时出现两个光标。
- Field label 保持既有 muted 颜色；不改字段字号、输入框尺寸、分组布局、提示文案或底图。

##### h011-supplement-info-all-states 选择弹窗：打开、滚动、选中、关闭

- 9 类选择入口均点击整行打开：Date of birth、Gender、Education Degree、Work status、Monthly Income、Region、City、第一联系人 Relationship、第二联系人 Relationship。
- Date of birth 使用原年／月／日滚轮弹窗；其余 8 类均复用原 Work status 单选弹窗的结构与视觉。标题对应当前字段，不改变原底层表单布局。
- 支持滚动列表、真实鼠标滚轮、点击选项；键盘在滚轮内支持上下方向键及 Home／End。居中指示器内选中项采用蓝色加粗，离开选中位置后恢复灰色常规字重；滚动吸附与初始位置保持可用。
- 关闭按钮复用日期弹窗的关闭样式，不保留历史截图捕获的焦点框；正常键盘焦点外观保留。点击关闭 icon、弹窗外遮罩、Confirm 或按 Esc 均关闭弹窗；键盘焦点在打开的弹窗内循环，关闭后返回触发字段。
- **本轮不回填任何选择结果**：滚动或点选仅切换弹窗内部选中状态；Confirm 也只关闭，不修改表单中的选择文字或字段值。关闭和打开弹窗不清除已在输入框内录入的文字。
- 已填写示例打开选择器时，能在数据中匹配的当前显示值作为初选项，例如 Female、IT Engineer、150,000-300,000 NGN、Lagos／Ikeja；无匹配值时从列表首项开始。不据此编造业务默认值。

##### h011-supplement-info-all-states 选项来源与省市联动

| 数据 | 本轮批准的数据源与约束 |
| --- | --- |
| KYC 字段、Hint、选择项 | `inputs/尼日利亚kyc.csv`；保留 CSV 原文与选项差异，不纠正拼写、不合并不同联系人的关系枚举。 |
| Monthly Income | 使用 CSV 的 **2026 年 3.0 版本**：`0-70,000 NGN`、`70,000-150,000 NGN`、`150,000-300,000 NGN`、`300,000-500,000 NGN`、`500,000-1,000,000 NGN`、`Above 1,000,000 NGN`。 |
| Work status | 保留 CSV 对应的全部 33 个原选项。 |
| 第一联系人 Relationship | `parent`、`spouse`、`children`、`sibili`、`colleague`。 |
| 第二联系人 Relationship | `parent`、`spouse`、`children`、`sibiling`、`friend`、`colleague`。 |
| Region／City | `inputs/省市区映射关系表 - 尼日利亚.csv`；有效数据为 37 个地区、622 个城市，说明行不作为选项。以原 province_id／city_id 关联，不使用示例城市替代真实映射。 |

- Region 弹窗点击 Confirm 时，仅把当前地区保存在本页临时交互上下文，用于随后 City 弹窗筛选；不写回 Region 表单显示值。关闭 icon、遮罩或 Esc 不更新该临时地区。
- City 依次使用临时确认地区、已填写示例可匹配的地区；均不存在时，用 CSV 首个地区 Abia 的城市展示可滚动选项，使所有选择入口均可打开。该兜底仅是本地预览行为，不视为业务上已选择地区。
- 暂不因表单 Region 未回填而阻止 City 打开，也不在此预览分支触发 `Please select the previous level first`。该文案保留为原业务校验需求；真实服务和选择结果回填接入后，再确认校验触发时机。
- 选择数据已内嵌供本地预览，不发起外部请求，不接入选项服务或提交接口。

##### h011-supplement-info-all-states 日期滚轮

- 年份范围按 KYC CSV：当前年减 70 至当前年减 18（含边界）；当前预览为 1956—2008。年份、月份、日期均可滚动或点选，且初始位置不锁死。
- 年／月变化时同步该月有效日期，区分大小月及闰年二月；若当前日期超出新月份的最大天数，调整到该月最后一天。
- 已填写生日示例 `1994-06-15` 打开时对齐对应滚轮位置；原日期弹窗静态初始示例保留。
- Confirm 为可用状态，点击仅关闭日期弹窗，**不把年／月／日回填到 Date of birth**。

##### h011-supplement-info-all-states 本轮交付与原业务目标的边界

- 本轮正式确认 h011-supplement-info-all-states 的 13 个评审状态：`default`、`filled`、`active`、`fieldError`、`selectorOpen`、`dateOpen`、`genderOpen`、`educationOpen`、`incomeOpen`、`regionOpen`、`cityOpen`、`firstRelationshipOpen`、`secondRelationshipOpen`。
- 已批准效果及以上交互不得借流程迁移重新设计；后续修改批准稿须先 fork 到 working，再经用户确认。
- 原业务目标保留但未由本轮本地预览实现或验证：BVN／NIN／联系人 11 位数字校验、联系人号码去重、首个错误字段定位、Next Step 提交与进入 h013-receiving-bank-account-all-states、返回触发 o012-supplement-info-exit-retention-open、额外联系人新增／删除及服务数据持久化。字段清单中的必填、位数等属于产品规则，不应把当前自由文本演示误认成已实现全部校验。
- o012-supplement-info-exit-retention-open、h013-receiving-bank-account-all-states 不因 h011-supplement-info-all-states 的批准自动获批；其他尚未确认页面保持待确认。

**需设计状态**：保留原个人／工作／家庭分组、必填／选填、填写／选择、错误与长表单状态；本轮追加确认输入框聚焦／输入／清空和各字段选择弹窗的本地交互，不增加独立页面编号。

---

#### o012-supplement-info-exit-retention-open｜资料填写挽留弹窗

**页面内容**：

- 关闭按钮。
- 正文：`Hold on! You’re just steps away from getting your loan. Complete a few more details, and you're good to go!`
- 按钮：`Continue`。

**交互补充**：

- h011-supplement-info-all-states 离开表单时展示；`Continue` 关闭弹窗继续编辑，关闭按钮请求返回上一页，不丢失已填内容。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

#### h013-receiving-bank-account-all-states｜绑定收款银行账户页

**页面标题**：`Bind Bank Account`。

**页面目的**：展示收款银行与账户号码填写区域。

**页面内容**：

- 返回按钮。
- 标题：`Bind Bank Account`。
- 说明：`You need to bind your bank account to receive loans.`
- 银行选择框：`Bank name`。
- 账户号码输入框：`Account number`。
- 位数提示：`X/10`。
- 银行选择弹层：银行名称选项。
- 提示：`Rest assured, we do not share your information with anyone.`
- 按钮：`Confirm`，含禁用、可用外观。
- 底部提示：`Please ensure that you have linked a valid bank account. Otherwise, you may not receive the loan. Verification does not incur any charges.`

**交互补充**：

- 从 h011-supplement-info-all-states 通过校验后进入同一设计的银行绑定步骤；银行选择器确认后回显所选项，账号只收数字、最多 10 位并实时显示 `X/10`。银行未选或账号不足 10 位时不可提交；成功绑定后进入 h007-home-all-states 的 o014-home-credit-preparation-countdown 准备态，失败不提前跳转；返回 h011-supplement-info-all-states 保留资料。

**需设计状态**：银行选项、账户位数提示、按钮禁用／可用。

---

### 4.4 授信与贷款申请（编号014—022的h/o条目）

#### o014-home-credit-preparation-countdown｜授信准备／倒计时页

**页面标题**：`Preparing...`

**页面内容**：

- 标题：`Preparing...`
- 倒计时区域：分:秒:毫秒。
- 等待提示：`We are preparing loan proposals for you. Please be patient.`

**交互补充**：

- 银行绑定确认成功后在 h007-home-all-states 内显示准备中遮罩；预览倒计时仅为示例，正式时长及结果由服务返回，不据倒计时直接判定授信结果。

**需设计状态**：准备中、倒计时；准备中状态插画／`Icon`。

---

#### h015-credit-rejection-all-states｜授信拒绝页

**页面标题**：`Application was reject`。

**页面内容**：

- 返回按钮。
- 标题：`Application was reject`。
- 状态正文：
  - `Sorry, your request has been denied. Please try again later.`
  - `Sorry, your remaining available amount is not enough to apply for the next loan. Please try again after paying off the loan.`
  - `Sorry, the number of loans you have applied for has reached the limit. Please settle a loan before reapplying.`
- 反馈提示：`If you have any questions, please leave us a message. Click for feedback .`
- 按钮：`Confirm`。
- `Banner` 区域。

**交互补充**：

- 按拒绝、额度不足、借款数量上限分别显示对应文案；反馈入口进入 h057-feedback-all-states。返回及 `Confirm` 的实际落点尚需宿主路由确认，不从预览推断。

**需设计状态**：拒绝、剩余额度不足、贷款数量达到上限；拒绝、额度不足或数量上限对应的状态插画／`Icon`。

---

#### h016-loan-application-all-states｜贷款申请页

**页面标题**：`Loan Application`。

**页面目的**：集中呈现借款金额、期限、到账金额、收款账户、优惠券与还款计划。

**页面内容**：

- 返回按钮。
- 标题：`Loan Application`。
- 贷款金额：`₦ {贷款金额}`，附编辑图标。
- 贷款天数：`Total loan days`：`{天数} Days`。
- 单期还款方式：`One time repayment`。
- 分期还款方式：`Repay in {期数} payments`。
- 到账金额：`Receive amount`：`₦ {到账金额}`。
- 收款账户：`Receive account`：`**** {银行账户后四位}`。
- 还款计划摘要：`Repayment plan`、`₦ {首期应还金额}`、`{首期还款日期}`。
- 优惠券：`Coupon`。
- 优惠券展示状态：
  - `Choose the coupon`。
  - `Not available`。
  - 提额券：`+ ₦ {提额金额}`。
  - 申贷免息券：`- {减息比例} Interest`。
- 逾期提示：`If you do not repay this loan by the final due date, you will be charged penalty interest under the term of use.`
- 协议复选框：`I have read, understood and accepted the Terms of Use and the Privacy Policy.` 其中 `Terms of Use`、`Privacy Policy` 为超链接，需设计可点击样式。
- 底部按钮：`Get money`。

**`Toast` 提示**：

- `Check to agree to the Privacy Policy and Terms of Use`
- `The best coupon has been selected for you`
- `Coupons can only be used when ordering the full amount`

**交互补充**：

- 金额、期限、到账明细、还款计划、账户与优惠券依次打开 o017-loan-application-amount-selector-open、o018-loan-application-term-selector-open、o019-loan-application-receive-amount-detail-open、o020-loan-application-repayment-plan-open、o021-loan-application-receiving-account-selector-open、o022-loan-application-coupon-selector-all-states 内嵌弹层；已确认选择回显到本页。协议链接进入对应文档；未勾选时点 `Get money` 展示原有协议 Toast 且不提交，勾选后展示提交中并等待实际业务结果；返回可打开 o023-loan-application-exit-retention-open。

**需设计状态**：金额、期数、账户、优惠券未选／已选／不可用、协议复选框、提示文案。

---

##### o017-loan-application-amount-selector-open｜贷款金额选择弹窗

**页面标题**：`Select loan amount`。

**页面内容**：

- 关闭按钮。
- 标题：`Select loan amount`。
- 提示：`Loan amount limit may vary with the loan time you choose.`
- 金额滚轮：`₦ {可选金额}`。
- 按钮：`Confirm`。

**交互补充**：

- 滚动选择可借金额，`Confirm` 后回显并更新 h016-loan-application-all-states 相关金额，关闭不应用当前未确认选择；金额档位由实际产品配置提供。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

##### o018-loan-application-term-selector-open｜贷款期限选择弹窗

**页面标题**：`Select loan days`。

**页面内容**：

- 关闭按钮。
- 标题：`Select loan days`。
- 提示：`Loan amount limit may vary with the loan time you choose.`
- 产品卡片：
  - `Best option` 标签。
  - `{贷款总天数} Days`。
  - `Loan amount limit`：`{可贷金额}`。
  - `Repayment type`。
  - `One time repayment`。
  - `Repay in {期数} payments`。
- 按钮：`Confirm`。

**交互补充**：

- 选择单期或分期期限卡，`Confirm` 后回显至 h016-loan-application-all-states 并更新还款方式，关闭保留已确认值；可贷上限由所选产品配置决定。

**需设计状态**：单期产品、分期产品、`Best option` 标签；弹窗背景遮罩。

---

##### o019-loan-application-receive-amount-detail-open｜到账金额详情弹窗

**页面标题**：`Receive amount detail`。

**页面内容**：

- 关闭按钮。
- 标题：`Receive amount detail`。
- 申请金额：`Loan Amount`：`₦ {申请金额}`。
- 优惠券：`Coupon`；状态文案同贷款申请页。
- 贷前费用：`Interest fee`：`- ₦ {费用金额}`。
- 到账金额：`Receive Amount`：`₦ {到账金额}`。
- 按钮：`Confirm`。

**交互补充**：

- 从 h016-loan-application-all-states 到账金额入口打开，仅展示随已选金额及券变化的明细；`Confirm`／关闭返回 h016-loan-application-all-states，不独立发起借款。

**需设计状态**：金额与费用、优惠券状态；弹窗背景遮罩。

---

##### o020-loan-application-repayment-plan-open｜还款计划详情弹窗

**页面标题**：`Repayment plan`。

**页面内容**：

- 标题：`Repayment plan`。
- 期次：`1st`、`2nd`、`3rd`、`4th`……`xth payment`。
- 日期：`Date`：`{yyyy-mm-dd}`。
- 应还金额：`Amount`：`₦ {本期金额}`。
- 每期本金：`Borrowed amount`：`₦ {本期本金}`。
- 每期利息：`Interest`：`₦ {本期利息}`。
- 用券后利息金额展示。
- 关闭按钮、确认按钮。

**交互补充**：

- 从 h016-loan-application-all-states 还款计划入口打开，各期按当前申请参数展示日期、金额、本金和利息；关闭或确认回到 h016-loan-application-all-states，不独立变更申请参数。

**需设计状态**：各期本金／利息、用券后利息；弹窗背景遮罩。

---

##### o021-loan-application-receiving-account-selector-open｜收款账户选择弹窗

**页面标题**：`Received account`。

**页面内容**：

- 标题：`Received account`。
- 右上角关闭按钮。
- 银行名称。
- 银行账号：`******{后四位}`。
- 账户勾选框，含选中、未选中外观。
- 按钮：`Confirm`。

**交互补充**：

- 选择已绑定收款账户并确认后回显到 h016-loan-application-all-states；关闭不提交本次选择，实际账户列表由服务提供。

**需设计状态**：账户选中／未选中；弹窗背景遮罩。

---

##### o022-loan-application-coupon-selector-all-states｜申贷优惠券选择弹窗

**页面标题**：`Choose the coupon`。

**页面内容**：

- 标题：`Choose the coupon`。
- 确认按钮：`Confirmed`。
- 可用分组：`Choose the coupon`。
- 不可用分组：`Coupon not available`。
- 卡片：券额、券名、有效期、勾选框／不可用原因。
- 选中、未选中、不可用外观。
- 不可用原因文本区域。
- 提额券全额使用提示：`Only available with full loan`。

**空状态**：

- 空状态插画，与下方空状态文案组合展示。
- 空状态：`There are currently no coupons available.`

**交互补充**：

- 可用券支持选中／取消并确认回显至 h016-loan-application-all-states；不可用券仅展示原因，空列表展示既有空状态。是否自动选最优券以实际券规则为准，不由预览例子决定。

**需设计状态**：空状态、可用／不可用、选中／未选中、不可用原因；弹窗背景遮罩；空状态插画。

---

##### o023-loan-application-exit-retention-open｜申贷挽留弹窗

**页面内容**：

- 关闭按钮。
- 正文：`Almost there! Just one more step to unlock the funds you need.`
- 正文：`Seize this chance before it's gone!`
- 按钮：`Continue`。

**交互补充**：

- h016-loan-application-all-states 返回时展示；`Continue` 关闭弹窗并留在 h016-loan-application-all-states。批准预览中的关闭按钮仅关闭弹窗，不足以证明会离开页面；实际放弃申请的返回动作及落点待产品确认。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

#### h024-loan-review-processing｜提交成功／信审处理中页

**页面标题**：`Submission successful`。

**页面内容**：

- 返回按钮。
- 标题：`Submission successful`。
- 正文：`Congratulations, your application has been submitted.We will review as soon as possible and disburse the loan to you.`
- 按钮：`OK`。

**交互补充**：

- 按审核中结果展示；返回／`OK` 仅请求宿主导航，实际落点待路由确认，不能视为已经放款。

**需设计状态**：默认内容与已列出的提示、操作外观；提交成功／审核中状态插画／`Icon`。

---

#### h025-loan-rejection-default｜信审拒绝页

**页面标题**：`Application Rejected`。

**页面内容**：

- 返回按钮。
- 标题：`Application Rejected`。
- 正文：`Sorry, your request has been denied.Please try again later.`
- 按钮：`OK`。

**交互补充**：

- 拒绝状态的返回／`OK` 由宿主导航决定；不可根据预览推断重试资格和冷却时间。

**需设计状态**：默认内容与已列出的提示、操作外观；申请被拒绝状态插画／`Icon`。

---

#### h026-auto-loan-success-all-states｜自动申贷成功页

**页面标题**：`Loan disbursement`。

**页面内容**：

- 返回按钮。
- 标题：`Loan disbursement`。
- 提示：`Congratulations, your application has been submitted.We will review as soon as possible and disburse the loan to you.`
- 到账金额：`Receive amount`：`₦ +{到账金额}`。
- 收款账户：`Receive account`；账号外观为 `Wallet {手机号}` 或 `{银行名称} {银行账号后四位}`。
- 还款计划：`Payment plan`。
- 期数：`{期数} Installment(s)`。
- 日期：`{yyyy-mm-dd}`。
- 金额：`₦ +{本期待还金额}`。
- 每期详情：期数、日期、当期待还金额、`Borrow amount`、`Interest`。
- 贷前费用名称：`Interest fee`。
- 免息说明：`If you are not satisfied with the loan plan, you can repay the loan interest-free within {免息小时数} hours after the loan is successfully transferred.`
- 按钮：`Loan disbursement`。

**交互补充**：

- 钱包或银行卡收款信息与各期计划随当前结果显示；返回及底部动作请求宿主处理，不以点击行为推断真实到账。

**需设计状态**：收款账户、分期计划、免息说明；申请已提交状态插画／`Icon`。

---

#### h027-loan-disbursement-processing｜放款处理中页

**页面标题**：`Disbursing...`

**页面内容**：

- 返回按钮。
- 标题：`Disbursing...`
- 正文：`Approved. The loan is being disbursed to your receiving account..`
- 按钮：`OK`。

**交互补充**：

- 展示放款中的等待状态；返回／`OK` 请求导航，不在取得真实结果前切换为放款成功。

**需设计状态**：默认内容与已列出的提示、操作外观；放款处理中状态插画／`Icon`。

---

### 4.5 还款（编号028—042的h/o条目）

#### h028-repayment-list-default｜还款列表页

**页面标题**：`Repayment List`。

**页面目的**：集中展示各笔待还账单与还款、展期入口。

**页面内容**：

- 标题：`Repayment List`。
- 一笔账单对应一张卡片。
- 卡片字段：
  - `Amount Due`：`₦ {待还金额}`。
  - `Current Installment`：`{1st／2nd／3rd／4th……}`。
  - `Due Date`：`{yyyy-mm-dd}`。
  - 逾期日期状态：`Overdue {天数} days`。
  - 还款按钮：`Repay`（旧版为 `Pay Now`）。
  - 展期按钮：`Extend`。
- 展期 `Banner`（一个完整组件）：
  - 文案：`Is your loan about to expire? Learn more about loan extensions right now!`
- 安全提示：`For secure and timely processing, make repayments only through the app or an official company-named account.`
- 非银行卡支付提示：`Non-card payments are applied by due-date priority.`

**空状态**：

- 空状态插画，与下方空状态文案组合展示。
- 空状态：`No Repayment`。

**交互补充**：

- 底部导航切换 h007-home-all-states／h028-repayment-list-default／h043-personal-center-default；账单 `Repay` 打开该账单 h029-repayment-detail-all-states，展期按钮、Banner 或整行展期入口进入 h039-extension-guide-default。无账单时仅展示空状态，不平铺有账单内容。

**需设计状态**：普通账单、逾期账单、无账单、展期入口；空状态插画。

---

#### h029-repayment-detail-all-states｜还款详情页

**页面标题**：`Repay my loan`。

**页面目的**：展示应还金额、分期明细、优惠券及还款相关提示。

**页面内容**：

- 返回按钮。
- 标题：`Repay my loan`。
- 顶部金额：`Due amount`；附金额编辑入口。
- 未逾期提示：`Due by {yyyy-mm-dd}`。
- 逾期提示：`Overdue {天数} day(s)`。
- 还款计划：`Repayment plan`。
- 期次选择提示：`Select the periods to be paid`。
- 期次勾选框、圆点期次标识。
- 期次日期状态：`{yyyy-mm-dd}`、`Paid off`、`Overdue {天数} day(s)`。
- 本期待还金额。
- 每期明细：`Borrowed amount`、`Interest`、`Penalty interest`。
- 计划展开及收起外观；每期明细展开及收起外观。
- 宽限期提示：`Limited time Penalty interest waive -₦ {罚息金额}`。
- 提示：`If you do not repay this loan by the final due date, you will be charged late payment interest in accordance with the terms of use.`
- 提示：`Customers are required to cover all mobile money provider expenses associated with the loan. Standard carrier data and SMS charges may apply.`
- 优惠券入口：`Coupon`。
- 优惠券未选择状态：`Choose the coupon`、`Not available`。
- 优惠券已选择状态：`- ₦ {优惠券金额}`。
- 还款按钮：`Repay ₦ {还款金额} - {优惠券金额}`（保留原文的金额展示表达，非计算规则）。
- 限时免息按钮内文案：`Interest-free refund {hh:mm:ss}`。
- 展期按钮：`Extend repayment`。
- 展期引导：`Pay just ₦ {展期费用} to extend for {展期天数} days. View details.`
- 底部提示：`If you use bank transfer, cash, or other non-card methods, funds apply to earliest due installments across all payments.`

**`Toast` 提示**：

- 优惠券提示：`The best coupon has been selected for you`。

**提示气泡**：

- 提示气泡：`If you pay within {宽限期天数} days from the due date, we will cancel this fine.`

**操作反馈**：

- `Currently only one-time repayment is available`。

**交互补充**：

- 返回 h028-repayment-list-default；计划及未结清期次独立展开／收起，已结清期次无勾选和展开；期次选择影响待还额。金额、优惠券入口打开 o030-repayment-detail-amount-editor-all-states／o031-repayment-detail-coupon-selector-all-states；罚息减免说明可展开／收起。免息倒计时入口打开 o032-repayment-detail-interest-free-offer-open，常规还款进入 h034-repayment-method-all-states，展期引导／详情进入 o033-repayment-detail-extension-guide-open／h039-extension-guide-default；不支持的还款方式显示原操作反馈。

**需设计状态**：未逾期／逾期／已结清、计划与明细展开／收起、期次选择、优惠券状态、限时免息。

---

##### o030-repayment-detail-amount-editor-all-states｜还款金额编辑弹窗

**页面标题**：`The amount you want to repay`。

**页面内容**：

- 关闭按钮。
- 标题：`The amount you want to repay`。
- 金额输入框及当前还款金额。
- 按钮：`Confirm`，含禁用、可用外观。

**金额字段错误状态**：

- 所有金额报错显示在金额输入框下方，不使用 `Toast`。
- 优惠券金额报错：`The coupon can only be used when the repayment amount is greater than or equal to the amount currently due.`
- 金额输入框的错误说明区域；不作为默认正文展示。
- 错误文案：`The amount due cannot exceed the total payment amount ₦ {账单总待还金额}`。
- 错误文案：`The amount cannot be less than 100`。

**交互补充**：

- 输入金额并在字段下方展示小于最低额、超过账单额及券使用限制等错误；只有合法金额可点 `Confirm` 并回显 h029-repayment-detail-all-states，关闭保留上次确认值。

**需设计状态**：金额展示、金额错误、按钮禁用／可用；弹窗背景遮罩。

---

##### o031-repayment-detail-coupon-selector-all-states｜还款优惠券选择弹窗

**页面标题**：`Choose the coupon`。

**页面内容**：

- 标题：`Choose the coupon`。
- 确认按钮：`Confirmed`。
- 可用分组：`Choose the coupon`。
- 不可用分组：`Coupon not available`。
- 卡片：券额、券名、有效期、勾选框／不可用原因。
- 选中、未选中、不可用外观。
- 不可用原因文案：
  - `The refund amount must be greater than the coupon amount.`
  - `You must pay the amount due to use it.`
  - `Coupons are not valid for interest-free payments.`

**空状态**：

- 空状态插画，与下方空状态文案组合展示。
- 空状态：`There are currently no coupons available.`

**交互补充**：

- 可用券选择确认后回显到 h029-repayment-detail-all-states；不可用券不允许选，空列表展示既有插画与文案；关闭不提交新选择。

**需设计状态**：空状态、可用／不可用、选中／未选中、不可用原因；弹窗背景遮罩；空状态插画。

---

##### o032-repayment-detail-interest-free-offer-open｜限时免息弹窗

**页面标题**：`Don't need this loan?`

**页面内容**：

- 标题：`Don't need this loan?`
- 说明：`Paying the amount received from this order now can waive interest and pay off this loan.`
- 剩余到账金额：`₦ {金额}`。
- 按钮：`Pay`、`Need`。

**交互补充**：

- 从 h029-repayment-detail-all-states 独立免息入口打开；`Pay` 继续免息还款，`Need` 返回常规还款；`Pay` 的具体支付落点待确认，能否免息以实时资格与倒计时结果为准。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

##### o033-repayment-detail-extension-guide-open｜展期引导弹窗

**页面标题**：`The current payment amount is not enough to pay off the loan.`

**页面内容**：

- 标题：`The current payment amount is not enough to pay off the loan.`
- 正文：`But you just need to pay ₦ {展期费用} to extend it for {展期天数} days.`
- 说明：`Only a portion of the money is needed. After the extension`:
  - `You will not be in arrears,`
  - `You will not receive reminder calls,`
  - `You will have a better chance of successfully applying for a loan in the future.`
- 按钮：`Continue making repayments`、`Extend the refund date`。

**交互补充**：

- 从 h029-repayment-detail-all-states 展期引导进入；`Continue making repayments` 回到常规还款，`Extend the refund date` 进入展期流程；弹窗本身不提交展期。具体先进入 h039-extension-guide-default 说明还是 h040-extension-calculation-all-states 试算，须确认路由。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

#### h034-repayment-method-all-states｜还款方式页

**页面标题**：`Payment Method`。

**页面目的**：展示应付金额与可选支付方式。

**页面内容**：

- 返回按钮。
- 标题：`Payment Method`。
- 应付金额：`You need to pay {应付金额}`。
- 未逾期日期：`Due on {yyyy-mm-dd}`。
- 逾期日期：`{天数} day(s) overdue`。
- 推荐分组：`Recommended method`。
- 更多方式分组：`More method`。
- 更多方式展开／收起外观。
- 无推荐分组的普通列表外观。
- 还款方式条目及选中、未选中外观。
- 银行卡分组：`Repay with Band card`
- 添加银行卡：`+ Add a new card`。
- 已绑卡：银行图标、银行名称、账户后四位、单选框。
- 其他方式：`USSD repayment`、`Bank transfer`、`Repay with Monnify`、`Repay with Paystack`。
- 新增方式名称：`Pay with AicaPay`（历史标注为上线不展示，保留为隐藏状态条目）。
- 确认按钮：`Confirm`。
- 提示：`Non-card payments (bank transfer, cash, etc.) are applied to your earliest due installments across all payments.`

**交互补充**：

- 选择还款方式、展开／收起 `More method`；隐藏方式不参与选择。非银行卡方式先打开 o035-repayment-method-non-card-confirmation-open，银行转账和 USSD 分别接 h036-bank-transfer-default／h037-ussd-repayment-default；真实付款结果需支付服务确认。

**需设计状态**：推荐／普通列表、更多方式展开／收起、方式选中／未选中、隐藏条目。

---

##### o035-repayment-method-non-card-confirmation-open｜非银行卡还款确认弹窗

**页面标题**：`You're paying by “{还款方式名称}”`。

**页面内容**：

- 标题：`You're paying by “{还款方式名称}”`。
- 正文：`Your funds will settle your earliest due installments first across all payments. Continue?`
- 按钮：`Continue`、`Cancel`。

**交互补充**：

- `Cancel` 关闭并留在 h034-repayment-method-all-states，`Continue` 根据已选方式进入后续支付页面；确认弹窗不表示实际还款完成。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

##### h036-bank-transfer-default｜银行转账页

**页面标题**：`Bank Transfer`。

**页面内容**：

- 返回按钮。
- 标题：`Bank Transfer`。
- 应付金额：`You need to pay`。
- 说明：`Transfer and repay to the following bank account`。
- 银行选择框：`Bank`。
- 银行账户：`Account`。
- 账户名：`Account name`。
- 提示：`Press and hold to copy`。
- 按钮：`Return`。

**交互补充**：

- 页面提示长按账户复制；复制行为及可见反馈在批准交互列表中尚未定义，需确认平台实现。`Return`／返回到前一还款步骤，不能据此判定到账。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

##### h037-ussd-repayment-default｜USSD 还款页

**页面标题**：`USSD Repayment`。

**页面内容**：

- 返回按钮。
- 标题：`USSD Repayment`。
- 应付金额：`You need to pay`。
- 功能码：`USSD code`。
- 拨打按钮。
- 提示：`Please do not change the dialing number, otherwise you may fail in the repayment and will be responsible for the result.`
- 按钮：`Repaid`。

**交互补充**：

- 拨打按钮拉起系统拨号并使用展示的 USSD 码；`Repaid` 不代表支付已成功，支付结果仍以服务返回为准。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h038-repayment-processing｜还款处理中页

**页面标题**：`Processing`。

**页面内容**：

- 返回按钮。
- 标题：`Processing`。
- 还款处理中动画。
- 说明：`We are confirming your repayment result.`

**交互补充**：

- 进入后显示处理中动画，返回前一还款步骤或通过返回首页入口进入 h007-home-all-states；未获得实际结果前不切换成功／失败。

**需设计状态**：处理动画与状态说明；还款处理中状态插画／`Icon`。

---

#### 4.5.1 展期（h039-extension-guide-default、h040-extension-calculation-all-states、o041-extension-calculation-agreement-confirmation-open、o042-processing-toast-common-all-states）

##### h039-extension-guide-default｜展期说明页

**页面标题**：`Is your loan overdue? Extend your loan now!`

**页面目的**：解释展期概念、使用说明与费用。

**页面内容**：

- 返回按钮。
- 标题：`Is your loan overdue? Extend your loan now!`
- 小标题：`Learn more about extension payment.`
- 正文：`The extension allows you to extend the due date of your loan. When you are unable to repay the loan, you can use the extension function to extend the loan term.`
- 小标题：`How do I use the payment extension option?`
- 正文：`When your loan application is due, you will see the extension option at the bottom of the payment list page and the payment details page. When choosing to extend, you will be able to select the number of days for the extension. After confirmation, pay the extension fee within 2 hours for the extension to be successfully completed.`
- 小标题：`What is the extension fee?`
- 正文：`The extension fee depends on the outstanding principal balance and the number of days of extension, with the interest rate equivalent to the loan rate. If late payment interest has already accrued, it will also be included.`

**交互补充**：

- 由 h028-repayment-list-default 展期入口或 h029-repayment-detail-all-states 展期引导进入；批准设计给出了 h039-extension-guide-default 说明和 h040-extension-calculation-all-states 详情状态，但从说明状态转入详情的独立按钮或手势未定义，转场触发方式待确认。返回来源页面，阅读本页不提交展期。

**需设计状态**：默认内容与已列出的提示、操作外观；图文并茂，搭配说明插画或图示呈现展期概念、使用步骤与费用说明。

---

##### h040-extension-calculation-all-states｜展期详情／展期试算页

**页面标题**：`Extend repayment`。

**页面目的**：展示展期天数、费用及展期后的还款计划。

**页面内容**：

- 标题：`Extend repayment`。
- 天数选择：`Select extension days`。
- 天数选项示例：`7 days`、`14days`。
- 展期费用：`Fee for Extension`。
- 费用明细：`Extension fee`、`Penalty interest`。
- 还款计划：`Repayment plan`。
- 期数：`Loan terms`。
- 到期日：`Due date (extended)`。
- 日期展示：划线旧日期、展期后日期。
- 本金：`Borrow amount`。
- 利息：`Interest`。
- 罚息：`Penalty interest`。
- 罚息展示：划线旧金额、0；另有无罚息字段的外观。
- 协议复选框：`Accept the Legal Notice, Terms of Use, and Privacy Policy.` 其中 `Legal Notice`、`Terms of Use`、`Privacy Policy` 为超链接，需设计可点击样式。
- 底部按钮：`Extend Now`。

**交互补充**：

- 选天数后同步更新选中态、试算费用、日期及计划；三档以上仅天数卡片区域横滑，每期详情独立展开。协议链接打开文档且保留表单；未勾选点 `Extend Now` 打开 o041-extension-calculation-agreement-confirmation-open，勾选后才发出展期请求并显示 o042-processing-toast-common-all-states。示例选项仅在实际配置存在时展示。

**需设计状态**：天数选项、新旧日期、费用明细、有／无罚息、协议复选框。

---

##### o041-extension-calculation-agreement-confirmation-open｜展期协议确认弹窗

**页面内容**：

- 正文：`You have read, understand and accept (you must consent to this section) the Legal Notice, the Terms of use and the Privacy Policy`
- 按钮：`Cancel`、`Confirm`。

**交互补充**：

- `Cancel` 关闭且 h040-extension-calculation-all-states 保持未勾选；`Confirm` 勾选协议并回到 h040-extension-calculation-all-states，仍须再次主动点 `Extend Now` 才提交。

**需设计状态**：默认内容与已列出的提示、操作外观；弹窗背景遮罩。

---

##### o042-processing-toast-common-all-states｜展期／还款处理中提示

**`Toast` 提示**：

- `An extension processing, please wait for the result`
- `A payment processing, please wait for the result`

**交互补充**：

- 根据展期／还款请求显示对应处理中 Toast；提示只表示请求处理中，非完成结果。

**需设计状态**：展期处理中、还款处理中。

---

### 4.6 个人中心与账户管理（编号043—065的h/o条目）

#### h043-personal-center-default｜个人中心

**页面目的**：汇集个人信息、交易、优惠券、账户及支持入口。

**页面内容**：

- 顶部问候：`Hello {First name}`。
- 手机号。
- 基本信息入口。
- 交易模块：`Borrow history`、`Transactions`。
- 列表入口：`Coupon`、`Feed back`、`Bank account`、`Bank card`、`Privacy Policy`、`Setting`、`About us`。
- 底部导航：`Apply`、`Repay`、`Personal`。

**交互补充**：

- 入口分别到 h044-personal-information-filled、h045-borrow-history-all-states、h047-transactions-all-states、h056-coupon-list-all-states、h057-feedback-all-states、h049-bank-account-list-default、h050-bank-card-list-default、隐私政策、h060-settings-all-states、h059-about-us-all-states；底部导航到 h007-home-all-states／h028-repayment-list-default／当前 h043-personal-center-default。

**滚动补充**：保留个人中心内容的原生手势和滚轮滚动，不通过取消事件锁住内容。蓝色渐变只铺设在上方账户／快捷入口区域并延伸到白色列表的顶部圆角终点；根页面和底部露出区域保持白色，滑动时不得露出蓝色背景。最后一个 About us 菜单项在正常滚动到底时距固定底部导航 16px；底部导航保持固定。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h044-personal-information-filled｜个人信息页

**页面标题**：`Personal information`

**页面内容**：

- 页面内容
    - 页面标题：`Personal information`
    - 字段名称：同基本资料页。
    - 字段值：用户填写内容。
    - 已填写的个人资料字段；不含紧急联系人信息。

**交互补充**：

- 仅只读展示资料，返回 h043-personal-center-default；本页无保存或编辑操作。

**需设计状态**：已填写信息展示。

---

#### h045-borrow-history-all-states｜借款历史页

**页面标题**：`Borrow History`。

**页面内容**：

- 标题：`Borrow History`。
- 日期筛选：`From {yyyy-mm-dd} to {yyyy-mm-dd}`。
- 贷款状态：`Successful`、`Fail`、`Processing`。
- 贷款金额：`Borrowed amount`。
- 到期日期：`Duedate`：`{yyyy-mm-dd}`。
- 申请日期：`Application date`：`{yyyy-mm-dd}`。
- 期数：`Installment`。

**交互补充**：

- `From`／`To` 点击打开日期选择，取消不应用更改，确认时校验区间并筛选；无记录时显示批准设计中的空态，其具体文案与插画以设计为准。点击状态记录在同页打开 h046-loan-detail-all-states，详情返回保留筛选，列表返回 h043-personal-center-default。

**需设计状态**：`Successful`、`Fail`、`Processing`。

---

#### h046-loan-detail-all-states｜贷款详情页

**页面标题**：`Detail`

**页面内容**：

- 页面标题：`Detail`
    - 每期详情：`Installment X  {X为期数}`
        - 借据`ID`：`Lend Number`
        - 借据状态：`Status`
        - 申请时间：`Apply Time`
        - 放款时间：`Loan Transfers Time`
        - 借款人：`Borrower`
        - 收款账号：`Receive Account`
        - 贷款金额：`Loan amount`
        - 当期天数：`Period`
        - 截止日期：`Due Date`
        - 贷前费用：`Interest fee`
        - 到账金额：`Receive Amount`
        - 利息：`Interest`
        - 罚息（未付）：`Penalty Interest (Paying)`
        - 罚息（已付）：`Penalty Interest (Pay off`）
- 未放款时间及未逾期罚息占位：-。

**交互补充**：

- 由 h045-borrow-history-all-states 选中记录打开内嵌期次详情；按实际记录展示占位和分期字段，返回上次筛选的 h045-borrow-history-all-states，不增加独立路由。

**需设计状态**：分期详情、未放款／未逾期占位。

---

#### h047-transactions-all-states｜交易流水页

**页面标题**：`Transactions` 

**页面内容**：

- 页面标题：`Transactions` 
- 日期筛选：
    - `From yyyy-mm-dd to yyyy-mm-dd`
- 流水信息：
    - 流水类型：`Repayment`、`Loan`；
    - 流水状态：`Successful`、`Fail`、`Processing`
    - 流水日期`Date`：`yyyy-mm-dd`
    - 流水金额`Amount`：`₦ {金额}`

**空状态**：

- 空状态插画，与下方空状态文案组合展示。
- 空状态：`No data`。

**交互补充**：

- 日期选择取消不保存，确认后校验范围并筛选，无结果显示 `No data`；点击流水在同页打开 h048-transaction-detail-all-states，详情返回仍保留筛选，列表返回 h043-personal-center-default。

**需设计状态**：成功／失败／处理中、无数据；空状态插画。

---

#### h048-transaction-detail-all-states｜交易详情页

**页面标题**：`Detail` 

**页面内容**：

- 页面标题：`Detail` 
- 页面信息
    - `Transactions Number`
    - `Type`：`Repayment`、`Loan`；
    - `Status`：`Successful`、`Failure`、`Processing`
    - `Transfers Time` ：`yyyy-mm-dd HH:mm:ss`
    - 还款账号：`Send Account`；收款账号：`Receive Account`。
    - `Amount`

**交互补充**：

- 由 h047-transactions-all-states 当前流水打开内嵌详情；按实际放款／还款类型展示对应账号及状态，返回上次筛选的 h047-transactions-all-states。

**需设计状态**：还款／放款类型、成功／失败／处理中。

---

#### h049-bank-account-list-default｜银行账户列表页

**页面标题**：`Bank Account`

**页面内容**：

- 返回按钮
- 页面标题：`Bank Account`
- 添加按钮：`Add a new account`
- 银行账户卡片
    - 银行`icon`
    - 银行名称
    - 银行账户号码脱敏后显示4位：`****XXXX`

**交互补充**：

- 返回 h043-personal-center-default；`Add a new account` 仅发出新增入口请求，现有批准设计未确定后续步骤，不能据此宣称绑定成功。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h050-bank-card-list-default｜银行卡列表页

**页面标题**：`Bank Card`

**页面内容**：

- 返回按钮
- 页面标题：`Bank Card`
- 添加按钮：`Add a new card`
- 银行账户卡片
    - 银行`icon`
    - 银行名称
    - 银行卡号：`****{后四位}`。

**交互补充**：

- 返回 h043-personal-center-default；`Add a new card` 打开本设计的内嵌 h051-repayment-card-binding-all-states，后续 h052-bank-card-pin-verification-all-states、h053-bank-card-phone-verification-all-states、h054-bank-card-otp-verification-all-states、o055-bank-card-verification-processing-all-states 按步骤返回。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h051-repayment-card-binding-all-states｜绑定还款卡页

**页面标题**：`Bind Bank Card`

**页面内容**：

- 返回按钮
- 页面标题：`Bind Bank Card`
- 页面文案：
    - `You need to bind your debit card for loan repayment.`
    - 你需要绑定你的借记卡来偿还贷款。
- 银行卡号码输入框：`Card number`
- 月份输入框：`MM`
- 年份输入框：`YY`
- 银行卡安全码输入框：`CVV`
- 提示文案：`Note:We will make a refundable payment of ₦50 to verify your account.Please ensure that there is at least ₦50 in your account.Don't worry,you'll get the refund within 24 hours.`
- 底部提示文案：`I agree to submit this bank card verification,and authorize {App名称} and third-party payment institutions to automatically debit this bank card in case I am unable to make the repayment on the scheduled repayment date.`
- 确认按钮：`Confirm`

**`Toast` 提示**：

- 错误提示：`Binding failed, please try again.`

**交互补充**：

- 默认不勾选扣款授权；勾选并填完卡号、有效期、CVV 后方可提交，缺项先定位字段而不是当作绑定失败。月份／年份输入两位依次移至下一个字段；确认后仅进入预览的 h052-bank-card-pin-verification-all-states，验证结果仍需真实服务。

**需设计状态**：卡信息输入、验证说明、验证失败。

---

#### h052-bank-card-pin-verification-all-states｜银行卡 PIN 验证页

**页面标题**：`Verify Your Card`

**页面内容**：

- 返回按钮
- 页面标题：`Verify Your Card`
- 页面文案：
    - `Enter PIN`
    - `Verify your card using your PIN.`
    - `Rest assured, we do not share your information with anyone.`
- `PIN`输入框：`PIN`
- 确认按钮：`Confirm`

**`Toast` 提示**：

- 错误提示：`Binding failed. Please check your card information and try again.`

**交互补充**：

- 输入 PIN 后确认才进入内嵌 h053-bank-card-phone-verification-all-states；返回 h051-repayment-card-binding-all-states 时清除敏感 PIN，预览切换不代表银行已验证。

**需设计状态**：`PIN` 输入、验证错误。

---

#### h053-bank-card-phone-verification-all-states｜银行卡手机号验证页

**页面标题**：`Verify Your Card`

**页面内容**：

- 返回按钮
- 页面标题：`Verify Your Card`
- 页面文案：
    - `Enter phone number`
    - `Verify your card using your phone number.`
- 手机号输入框：`Phone number`
    - 已输入位数提示：`X/11`
- 提交按钮：`Confirm`

**`Toast` 提示**：

- 错误提示：`Please input the correct phone number.`

**交互补充**：

- 手机号仅收数字、最多 11 位并实时显示 `X/11`；不足位留在本页展示原错误，足位才进入 h054-bank-card-otp-verification-all-states；返回 h052-bank-card-pin-verification-all-states。

**需设计状态**：手机号输入、位数提示、号码错误。

---

#### h054-bank-card-otp-verification-all-states｜银行卡 OTP 验证页

**页面标题**：`Verify Your Card`

**页面内容**：

- 返回按钮
- 页面标题：`Verify Your Card`
- 页面文案：
    - `Enter OTP`
    - `Verify your card using OTP. Please enter the OTP sent to your mobile phone number reserved by the bank`
- 验证码输入框：`OTP`
- 提交按钮：`Confirm`

**`Toast` 提示**：

- 错误提示：`Binding failed. Please check your card information and try again.`
- 错误提示：`Incorrect OTP`。

**交互补充**：

- 确认 OTP 时发出卡验证请求，清除敏感 OTP，展示内嵌 o055-bank-card-verification-processing-all-states；错误按原有反馈显示，预览流转不代表验证码已通过；返回 h053-bank-card-phone-verification-all-states。

**需设计状态**：`OTP` 输入、接收号码、验证码错误、验证失败。

---

#### o055-bank-card-verification-processing-all-states｜还款卡验证中弹层

**页面内容**：

- 弹层文案：`Processing...`
- 验证中动画。

**`Toast` 提示**：

- 错误提示：`Binding failed. Please check your card information and try again.`

**交互补充**：

- 显示 `Processing...` 遮罩直到实际结果返回；失败时关闭遮罩展示原有失败 Toast；不得按时间自动模拟成功。

**需设计状态**：验证中动画；弹窗背景遮罩。

---

#### h056-coupon-list-all-states｜优惠券列表页

**页面标题**：`Coupon`。

**页面目的**：按可用性展示优惠券、面值、有效期和使用状态。

**页面内容**：

- 返回按钮。
- 标题：`Coupon`。
- 分栏：`Available`、`Unavailable`。
- 券类型：提额券、申贷免息券、还款券、免罚息券。
- 券卡片：面值、券名、有效期。
- 面值外观：`₦ {金额}`、`{百分比}`。
- 有效期：`yyyy-mm-dd`。
- 长券名省略号外观。
- 状态文字：`Usable`、`In use`、`Already used`、`Expired`。
- 未激活／不可使用外观：无按钮文案。

**交互补充**：

- `Available`／`Unavailable` 切换对应列表与选中态；券只读不在本页核销。无券展示空态，返回 h043-personal-center-default。

**需设计状态**：可用／不可用分栏、待使用／使用中／已使用／已过期、未激活外观。

---

#### h057-feedback-all-states｜用户反馈页

**页面标题**：`Feedback or Suggestions`。

**页面目的**：展示问题分类、说明、图片附件和联系方式表单。

**页面内容**：

- 返回按钮。
- 标题：`Feedback or Suggestions`。
- 提示：`If you encounter any problems while using our services, or have ideas and suggestions about the app, please leave us a message`。
- 反馈历史入口：`Feedback Problem History`。
- 类型：`What problems do you face?`
- 类型占位：`Select your problem type`。
- 问题：`Which alternative applies?`
- 问题占位：`Select your problem`。
- 已选类型及问题名称，含长文本省略外观。
- 内容：`Describe your problem.`
- 内容说明：`Briefly describe the issue and attach up to 3 images, if needed.`
- 图片附件区域，最多 3 张。
- 联系信息：`Please provide your contact details.`
- 联系字段：`Name`、`Number`。
- 按钮：`Submit`。

**`Toast` 提示**：

- 提示：`Image size must not exceed 1 MB.`
- 提交反馈：`Thanks for your feedback`。

**`Push` 通知文案**：

- 反馈通知文案：`[{App名称}] Your feedback has been responded to, take a look!`

**表单校验反馈**：

- 提示：`Fill in the required information and submit`。

**交互补充**：

- 类型与问题弹层单选，确认回显、取消不变；可选值来自服务。描述限 512 字并实时计数；最多 3 张图片、单张不超过 1 MB，超限展示原 Toast，图片可独立删除并释放上传位。提交先校验必填，成功提示须等服务确认；历史入口打开内嵌 h058-feedback-history-all-states，返回 h043-personal-center-default。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h058-feedback-history-all-states｜反馈记录页

**页面标题**：`Feedback Problem History`

**页面目的**：展示反馈记录、客服回复与评价区域。

**页面内容**：

- 返回按钮；
- 页面标题：`Feedback Problem History`
- 反馈内容：
    - 反馈类型：回显用户所选类型
    - 反馈状态
        - 处理中：`Processing`
        - 已完结：`Done`
    - 显示更少：`Show less`
    - 显示更多：`Show more`
    - 反馈问题：回显用户所选问题
    - 反馈正文：`Feedback` 回显用户反馈内容
    - 反馈图片
    - 反馈时间：`yyyy-mm-dd HH:mm:ss`
    - 回复正文：`Reply` 回显客服回复内容
    - 回复图片
    - 回复时间：`yyyy-mm-dd HH:mm:ss`
- 反馈操作
    - 结束反馈：`Problem solved`
        - 结束显示评价选择：`Are you satisfied with the answer?`
            - 满意：`Satisfied`
            - 不满：`Dissatisfied`
    - 继续反馈：`Add comment`
        - 继续显示编辑弹窗
            - 取消：`Cancel`
            - 提交：`Submit`
- 历史反馈类型占位：`Feedback log`。
- 客服回复：`Hi there! Thanks for getting in touch with {App名称}. Your message has been received, our support team will respond soon. Need quick help? Reach us directly at {客服电话}.`
- 历史客服电话：+2349035328377。

**空状态**：

- 空状态插画，与下方空状态文案组合展示。
- 空状态：`I haven't received your feedback yet.`

**交互补充**：

- 空态与有记录状态分开；处理中／已完结记录各自展开或收起并同步箭头和文案。已完结点 `Problem solved` 显示满意度，评价由服务处理；`Add comment` 打开弹层，取消不提交，评论非空才可提交。评论最多 512 字、最多 3 图、每图 1 MB，支持逐张删除；返回 h057-feedback-all-states。

**需设计状态**：空状态、处理中／已完结、展开／收起、回复、满意／不满评价；空状态插画。

---

#### h059-about-us-all-states｜关于我们页

**页面标题**：`About us`

**页面内容**：

- 返回按钮
- 页面标题：`About us`
- `Logo`
- 版本号
- `About us`：关于我们
- `Facebook`：`Facebook`主页
- `Website`：官网地址
- `Support Email`：客服邮箱
- `Support Hotline`：客服电话
- `Facebook messenger support`：`Facebook messenger`联系方式
- `Whatsapp support`：`Whatsapp`联系方式
- `Check app updates`：检查更新
- `Terms of use and Privacy Policy.`

**`Toast` 提示**：

- 版本提示：`It's already the latest version`。

**关联弹窗**：

- 客服电话联系弹窗：`{客服电话}`。

**交互补充**：

- 仅在配置存在时打开邮箱／社交／官网入口；客服电话一个直接拨号，多个先选择号码，关闭号码层留本页。检查更新后如已是最新版展示原 Toast；协议链接进对应原生页，返回 h043-personal-center-default。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h060-settings-all-states｜设置页

**页面内容**：

- `Delete account`。
- `Log Out`。

**交互补充**：

- `Delete account` 进入 h061-account-closure-reminder-all-variants 而不是立即注销；`Log Out` 打开确认弹窗，取消停留，确认后登出并回 h003-phone-number-all-states；返回 h043-personal-center-default。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h061-account-closure-reminder-all-variants｜注销提醒页（App 内／站外）

**页面标题**：`Delete account`。

**页面目的**：展示账户注销说明与确认入口。

**页面内容**：

- `App` 内页面返回按钮。
- 标题：`Delete account`。
- 正文：`Unfortunately,{App名称} cannot continue to provide services for you. Thank you for your continued companionship. Please confirm the following information before deleting your account to ensure that the account information can be deleted normally.`
- 小标题：`No loans in progress`。
- 说明：`There are no loans being applied for and no outstanding loans on your account. You voluntarily give up all account rights.`
- 小标题：`Cancellation regret time`。
- 说明：`If you log in to this account again within 30 calendar days, the account will be deemed not to be deleted.`
- 按钮：`Confirm`。

**交互补充**：

- App 与站外 H5 的 `Confirm` 分别进入 h062-account-verification-app-all-states／h063-account-verification-h5-all-states 验证，而不是直接注销；App 返回 h060-settings-all-states，H5 返回来源网页。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h062-account-verification-app-all-states｜账户验证页（App 内）

**页面标题**：`Account verification`。

**页面内容**：

- 返回按钮。
- 标题：`Account verification`。
- 提示：`Please verify mobile phone information`。
- 手机号字段：`Phone number`。
- 手机号 `Hint`：`Please enter your phone number`。
- 验证码字段：`OTP`。
- 验证码 `Hint`：`Please enter 4 digits OTP`。
- 发送按钮：`Send SMS`。
- 确认按钮：`Confirm`。

**校验反馈**：

- 提示：`Please input again`。
- 提示：`The account does not exist or the account has been canceled`。

**交互补充**：

- 输入手机号及 4 位数字 OTP，`Send SMS` 发起请求；倒计时禁用期间不可重复发送。字段缺失或错误显示原重试反馈，不提交注销；满足输入条件后等待真实结果决定 h064-account-closure-confirmation-all-variants 或失败态。

**需设计状态**：手机号、`OTP`、发送入口、错误提示。

---

#### h063-account-verification-h5-all-states｜账户验证页（站外）

**页面内容**：

- 包含 `App` 内验证页的标题、提示、手机号、`OTP`、发送按钮及确认按钮。
- 返回按钮。
- 图形验证码字段：`Img Code`。
- `Hint`：`Graphic code`。
- 图形验证码图片。

**校验反馈**：

- 错误提示：`Please input again`。
- 账户不存在提示：`The account does not exist or the account has been canceled`。

**交互补充**：

- 站外验证比 App 增图形码输入与刷新；刷新向服务获取新题而非自行生成有效答案。手机号、图形码或 4 位 OTP 缺失时显示错误，发送 SMS 受当前发送状态约束；验证结果需服务确认。

**需设计状态**：手机号、图形验证码、`OTP`、错误提示。

---

#### h064-account-closure-confirmation-all-variants｜注销确认页（App 内／站外）

**页面标题**：`Delete account Successed`。

**页面内容**：

- 返回按钮。
- 标题：`Delete account Successed`。
- 正文：`Unfortunately that you have left {App名称} temporarily. If you need loan help, we are always here to provide you with the most convenient services.`
- 说明：`Your personal information will be automatically deleted after 30 days. If you log in to this account again within 30 days, it will be deemed as canceling the account deletion. You are welcome to come back at any time.`
- 按钮：`Confirm`。

**交互补充**：

- 仅在服务确认注销成功时显示；`Confirm`／返回根据 App／站外来源离开结果页；30 天反悔期仅为既有说明，不由点击修改。

**需设计状态**：默认内容与已列出的提示、操作外观。

---

#### h065-account-closure-failure-h5-all-states｜注销失败页（站外 H5）

**页面标题**：`Delete account failed`。

**页面内容**：

- 返回按钮。
- 标题：`Delete account failed`。
- 状态正文：`This mobile number is already in the process of being cancelled.`
- 状态正文：`You still have an ongoing loan and can not apply to delete the account.`
- 按钮：`Confirm`。

**交互补充**：

- 站外 H5 按注销中／仍有贷款展示不同失败文案；`Confirm`／返回到来源流程。批准设计还绘制 App 同类失败状态，其正式适用性待确认。

**需设计状态**：正在注销、有进行中贷款。

---

## 5. 首页状态矩阵

| 首页状态 | 主信息 | 状态／主按钮 | 辅助内容 |
| --- | --- | --- | --- |
| 待申请：未授信 | `Loan amount up to ₦ {展示额度}` | `Check my credit` | `Please subject to the actual result`；授权复选框 |
| 待申请：已授信未申请／已结清 | `Available amount ₦ {可用额度}` | `Apply` | 授权复选框未选中／已选中外观 |
| 信审处理中 | `Loan amount`、`Loan installment`、`Total loan days` | `Reviewing` | 公共待还款模块 |
| 放款处理中 | `Loan amount`、`Loan installment`、`Total loan days` | `Disbursing` | 公共待还款模块 |
| 信审拒绝 | `Unfortunately` | `Try again later` | `Your application was not approved. Sign up later. Please try again later`；公共待还款模块 |

**公共待还款模块**：`Total Due Amount`、待还总金额、`Repay`；有订单展示 `The nearest due date is {yyyy-mm-dd}`，无订单展示 `No orders requiring payment`。

---

## 6. 弹窗、弹层与短提示清单

### 6.1 弹窗与弹层

| 编号 | 名称 | 内容类型 | 主要可见操作 |
| --- | --- | --- | --- |
| `o005-permission-exit-retention-open` | h002-permission-all-states 权限页退出挽留弹窗 | h002-permission-all-states 内嵌弹窗 | 新工作区 `o005-permission-exit-retention-open` v001（正式编号为 o005-permission-exit-retention-open；旧 ID 归档追溯） |
| `o006-splash-version-update-all-states` | h001-splash-default 启动版本更新弹窗 | h001-splash-default 内嵌弹窗 | 新工作区 `o006-splash-version-update-all-states` v001（正式编号为 o006-splash-version-update-all-states；旧 ID 归档追溯） |
| `o008-home-loan-confirmation-all-states` | 权限声明／贷款确认弹窗 | 弹窗 | 新工作区 `o008-home-loan-confirmation-all-states` v001（正式编号为 o008-home-loan-confirmation-all-states；旧 ID 归档追溯） |
| `o009-home-permission-settings-open` | o008-home-loan-confirmation-all-states 权限设置引导弹窗 | o008-home-loan-confirmation-all-states 内嵌弹窗 | 新工作区 `o009-home-permission-settings-open` v001（正式编号为 o009-home-permission-settings-open；旧 ID 归档追溯） |
| `o010-home-gps-prompt-all-states` | o008-home-loan-confirmation-all-states GPS 提示弹窗 | o008-home-loan-confirmation-all-states 内嵌弹窗 | 新工作区 `o010-home-gps-prompt-all-states` v001（正式编号为 o010-home-gps-prompt-all-states；旧 ID 归档追溯） |
| `o012-supplement-info-exit-retention-open` | 资料填写挽留弹窗 | 弹窗 | 新工作区 `o012-supplement-info-exit-retention-open` v001（正式编号为 o012-supplement-info-exit-retention-open；旧 ID 归档追溯） |
| `o017-loan-application-amount-selector-open` | 贷款金额选择弹窗 | 授信与贷款申请／贷款申请页 | 关闭按钮。；按钮：`Confirm`。 |
| `o018-loan-application-term-selector-open` | 贷款期限选择弹窗 | 授信与贷款申请／贷款申请页 | 关闭按钮。；按钮：`Confirm`。 |
| `o019-loan-application-receive-amount-detail-open` | 到账金额详情弹窗 | 授信与贷款申请／贷款申请页 | 关闭按钮。；按钮：`Confirm`。 |
| `o020-loan-application-repayment-plan-open` | 还款计划详情弹窗 | 授信与贷款申请／贷款申请页 | 关闭按钮、确认按钮。 |
| `o021-loan-application-receiving-account-selector-open` | 收款账户选择弹窗 | 授信与贷款申请／贷款申请页 | 右上角关闭按钮。；账户勾选框，含选中、未选中外观。；按钮：`Confirm`。 |
| `o022-loan-application-coupon-selector-all-states` | 申贷优惠券选择弹窗 | 授信与贷款申请／贷款申请页 | 确认按钮：`Confirmed`。；卡片：券额、券名、有效期、勾选框／不可用原因。 |
| `o023-loan-application-exit-retention-open` | 申贷挽留弹窗 | 授信与贷款申请／贷款申请页 | 关闭按钮。；按钮：`Continue`。 |
| `o030-repayment-detail-amount-editor-all-states` | 还款金额编辑弹窗 | 还款／还款页 | 关闭按钮。；按钮：`Confirm`，含禁用、可用外观。 |
| `o031-repayment-detail-coupon-selector-all-states` | 还款优惠券选择弹窗 | 还款／还款页 | 确认按钮：`Confirmed`。；卡片：券额、券名、有效期、勾选框／不可用原因。 |
| `o032-repayment-detail-interest-free-offer-open` | 限时免息弹窗 | 还款／还款页 | 按钮：`Pay`、`Need`。 |
| `o033-repayment-detail-extension-guide-open` | 展期引导弹窗 | 还款／还款页 | 按钮：`Continue making repayments`、`Extend the refund date`。 |
| `o035-repayment-method-non-card-confirmation-open` | 非银行卡还款确认弹窗 | 还款／还款方式 | 按钮：`Continue`、`Cancel`。 |
| `o041-extension-calculation-agreement-confirmation-open` | 展期协议确认弹窗 | 还款／展期 | 按钮：`Cancel`、`Confirm`。 |
| `o055-bank-card-verification-processing-all-states` | 还款卡验证中弹层 | 处理中弹层 | 处理中动画 |


### 6.2 Toast、字段错误与状态文案

| 所属内容 | 文案位置与展示形式 |
| --- | --- |
| 首页 | `h007-home-all-states`：顶部下拉刷新 `Loading`；更新失败、退出提示使用 `Toast` |
| 手机号与 `OTP` | `h003-phone-number-all-states`：号码校验反馈；`h004-otp-verification-all-states`：验证码错误 `Toast` |
| 权限与 `GPS` | `h002-permission-all-states`：加载过渡；`o008-home-loan-confirmation-all-states`：授权校验反馈；`o010-home-gps-prompt-all-states`：`GPS Toast` |
| 资料与联系人 | `h011-supplement-info-all-states`：表单错误高亮、校验反馈；上级选项提醒使用 `Toast` |
| 申贷与优惠券 | `h016-loan-application-all-states`：`Toast`；`o022-loan-application-coupon-selector-all-states`：空状态与券内不可用原因 |
| 还款与金额 | `h029-repayment-detail-all-states`：优惠券 `Toast`、操作反馈与气泡；`o030-repayment-detail-amount-editor-all-states`：金额输入框下方错误；`o031-repayment-detail-coupon-selector-all-states`：空状态与券内不可用原因；`o042-processing-toast-common-all-states`：处理中 `Toast` |
| 银行卡验证 | `h051-repayment-card-binding-all-states、h052-bank-card-pin-verification-all-states、h053-bank-card-phone-verification-all-states、h054-bank-card-otp-verification-all-states`：对应验证错误 `Toast`；`o055-bank-card-verification-processing-all-states`：验证中弹层及验证失败 `Toast` |
| 反馈与版本 | `h057-feedback-all-states`：图片错误／提交成功 `Toast`、必填项校验反馈与 `Push`；`h059-about-us-all-states`：版本 `Toast` 与客服电话弹窗 |
| 注销验证 | `h062-account-verification-app-all-states`、`h063-account-verification-h5-all-states`：校验反馈 |
| 列表空状态 | `h028-repayment-list-default`、`h047-transactions-all-states`、`h058-feedback-history-all-states`：无账单、无交易、无反馈；不与有数据内容同时平铺 |

具体英文文案保留在第 4 章对应页面的反馈或状态区块中。

---

## 7. UI 设计交付范围

**内部命名已迁移**：现有 14 项 working／approved 目录及 screenId 按 h（页面）／o（弹窗组件）统一命名；组件名称包含所属页面，末尾为状态。all-states 仅指当前 HTML 已批准的状态集合，不代表 PRD 尚未绘制状态也已完成。旧 P 目录由官方 archive 归档，原 versions 快照不改名、不改内容；本 PRD 的全部 65 项正式编号已同步为 h/o；页面 UI、状态和交互保持不变。现有目录迁移映射见 inputs/screen-naming-mapping.json，全部正式编号见 inputs/prd-h-o-mapping.json。

> **新工作区批准范围说明**：本表其余旧版 screenId 是历史只读设计映射，不等于 `nigeria-loan-ui-redesign-v2` 的正式批准状态。新工作区当前编号001—012的h/o条目、h028-repayment-list-default、h043-personal-center-default 已获批；本轮新增批准 h007-home-all-states、o008-home-loan-confirmation-all-states、o009-home-permission-settings-open、o010-home-gps-prompt-all-states、o012-supplement-info-exit-retention-open、h028-repayment-list-default 的现有草稿，不代表这些页面尚未绘制的业务状态也已交付。其余页面仍待逐页迁移与确认。表中历史 h011-supplement-info-all-states 内嵌 o012-supplement-info-exit-retention-open／h013-receiving-bank-account-all-states 的记录不构成本轮连带批准，正式来源以本新工作区 `approved/` 与版本快照为准。

**编号规则**：本 PRD 正式页面／组件编号统一为 h/o 三位序号-名称-状态，直接与当前及规划目录名对应。h 表示完整页面，o 表示弹窗、遮罩或 Toast；组件名称包含所属页面，多页面共用组件使用 common。旧数字顺序仅作为内部迁移追溯键，不再作为正文编号。仅改变名称，不增加需求项、不新增状态、不调整业务内容。尚未生成的条目只有命名规划，不代表已有 UI 或已经批准。

**历史工作区迁移记录（非 v2 批准状态）**：历史工作区曾按本表主需求编号为活动页面批准 screenId，并归档被替换的旧 ID；归档页与 versions 仅供历史追溯，不作为开发交付来源。一个设计可涵盖多个 PRD 编号（表中注明内嵌状态／弹层）。第 4 章的“交互补充”以本表当前需求编号为准，仅描述批准设计可见的行为；页面内回退、预览示例及服务结果未明确时均标为待确认。同属 h061-account-closure-reminder-all-variants 的注销流程有 App 和站外 H5 两个独立页面，分别以 `p61-account-closure-app` 和 `p61-account-closure-h5` 标识。h065-account-closure-failure-h5-all-states 在 PRD 中仅指站外 H5；App 失败展示为已批准设计扩展，后端适用性待核。`p04-otp` 已批准且保留，其 metadata.projectId 为旧值，文案取自尼日 PRD 的 OTP 规格；不能误删。

| 编号 | 页面／容器 | 所属模块 | 关键状态 | 对应已批准设计清单（screenId） |
| --- | --- | --- | --- | --- |
| `h001-splash-default` | 启动页（含 o006-splash-version-update-all-states 版本更新弹窗） | 启动与登录注册 | 默认启动、可配置更新弹窗及登录／权限跳转分支 | 新工作区 `h001-splash-default` v001（正式编号为 h001-splash-default；旧 ID 归档追溯） |
| `h002-permission-all-states` | 权限说明页（含 o005-permission-exit-retention-open 退出挽留弹窗） | 启动与登录注册 | 内容展示、长文纵向滚动、加载过渡、`Agree` 可用／禁用及返回挽留 | 新工作区 `h002-permission-all-states` v001（正式编号为 h002-permission-all-states；旧 ID 归档追溯） |
| `h003-phone-number-all-states` | 输入手机号页 | 启动与登录注册 | 空输入、已输入、按钮禁用／可用、格式错误 | 新工作区 `h003-phone-number-all-states` v001（正式编号为 h003-phone-number-all-states；旧 ID 归档追溯） |
| `h004-otp-verification-all-states` | `OTP` 验证页 | 启动与登录注册 | 登录／注册说明、短信／语音说明、输入中、倒计时、可重发、验证码错误 | 新工作区 `h004-otp-verification-all-states` v001（正式编号为 h004-otp-verification-all-states；旧 ID 归档追溯） |
| `o005-permission-exit-retention-open` | 权限说明页退出挽留弹窗 | h002-permission-all-states 内嵌弹窗 | 返回触发；关闭退出 App，继续留在 h002-permission-all-states | 新工作区 `o005-permission-exit-retention-open` v001（正式编号为 o005-permission-exit-retention-open；旧 ID 归档追溯） |
| `o006-splash-version-update-all-states` | 版本更新弹窗 | h001-splash-default 内嵌弹窗 | 按配置显示；`Update` 去 Google Play，可关闭时继续启动判断 | 新工作区 `o006-splash-version-update-all-states` v001（正式编号为 o006-splash-version-update-all-states；旧 ID 归档追溯） |
| `h007-home-all-states` | 首页 | 首页与授权 | 待申请／已授信未申请／已结清、信审处理中、放款处理中、信审拒绝；有／无待还订单、授权选中／未选中、顶部下拉刷新、更新失败／退出 `Toast`；待还款模块空状态插画 | 新工作区 `h007-home-all-states` v001（正式编号为 h007-home-all-states；旧 ID 归档追溯） |
| `o008-home-loan-confirmation-all-states` | 权限声明／贷款确认弹窗（含 o009-home-permission-settings-open 权限设置引导、o010-home-gps-prompt-all-states GPS 提示） | 首页与授权 | 确认弹窗、两次拒绝权限后的设置引导、GPS 提示及取消反馈 | 新工作区 `o008-home-loan-confirmation-all-states` v001（正式编号为 o008-home-loan-confirmation-all-states；旧 ID 归档追溯） |
| `o009-home-permission-settings-open` | 权限设置引导弹窗 | o008-home-loan-confirmation-all-states 内嵌弹窗 | 两次拒绝权限；取消关闭／设置跳转系统设置 | 新工作区 `o009-home-permission-settings-open` v001（正式编号为 o009-home-permission-settings-open；旧 ID 归档追溯） |
| `o010-home-gps-prompt-all-states` | `GPS` 提示弹窗 | o008-home-loan-confirmation-all-states 内嵌弹窗 | 取消关闭并提示 Toast／设置跳转系统设置 | 新工作区 `o010-home-gps-prompt-all-states` v001（正式编号为 o010-home-gps-prompt-all-states；旧 ID 归档追溯） |
| `h011-supplement-info-all-states` | 基本资料填写页 | 资料填写与身份认证 | 13 个评审状态；九输入 Hint／原生光标／首字符输入／清空，九选择入口、日期与省市弹窗交互；选择结果不回填 | 新工作区 `h011-supplement-info-all-states` v001（正式编号为 h011-supplement-info-all-states；旧 ID 归档追溯） |
| `o012-supplement-info-exit-retention-open` | 资料填写挽留弹窗 | 资料填写与身份认证 | 默认内容与已列出的提示、操作外观 | 新工作区 `o012-supplement-info-exit-retention-open` v001（正式编号为 o012-supplement-info-exit-retention-open；旧 ID 归档追溯） |
| `h013-receiving-bank-account-all-states` | 绑定收款银行账户页 | 资料填写与身份认证 | 银行选项、账户位数提示、按钮禁用／可用 | `p11-supplement-info`（内嵌状态／弹层） |
| `o014-home-credit-preparation-countdown` | 授信准备／倒计时页 | 授信与贷款申请 | 准备中、倒计时 | `p07-home`（内嵌状态／弹层） |
| `h015-credit-rejection-all-states` | 授信拒绝页 | 授信与贷款申请 | 拒绝、剩余额度不足、贷款数量达到上限 | `p15-loan-status` |
| `h016-loan-application-all-states` | 贷款申请页 | 授信与贷款申请 | 金额、期数、账户、优惠券未选／已选／不可用、协议复选框、提示文案 | `p16-loan-application` |
| `o017-loan-application-amount-selector-open` | 贷款金额选择弹窗 | 授信与贷款申请／贷款申请页 | 默认内容与已列出的提示、操作外观 | `p16-loan-application`（内嵌状态／弹层） |
| `o018-loan-application-term-selector-open` | 贷款期限选择弹窗 | 授信与贷款申请／贷款申请页 | 单期产品、分期产品、`Best option` 标签 | `p16-loan-application`（内嵌状态／弹层） |
| `o019-loan-application-receive-amount-detail-open` | 到账金额详情弹窗 | 授信与贷款申请／贷款申请页 | 金额与费用、优惠券状态 | `p16-loan-application`（内嵌状态／弹层） |
| `o020-loan-application-repayment-plan-open` | 还款计划详情弹窗 | 授信与贷款申请／贷款申请页 | 各期本金／利息、用券后利息 | `p16-loan-application`（内嵌状态／弹层） |
| `o021-loan-application-receiving-account-selector-open` | 收款账户选择弹窗 | 授信与贷款申请／贷款申请页 | 账户选中／未选中 | `p16-loan-application`（内嵌状态／弹层） |
| `o022-loan-application-coupon-selector-all-states` | 申贷优惠券选择弹窗 | 授信与贷款申请／贷款申请页 | 空状态、可用／不可用、选中／未选中、不可用原因；空状态插画 | `p16-loan-application`（内嵌状态／弹层） |
| `o023-loan-application-exit-retention-open` | 申贷挽留弹窗 | 授信与贷款申请／贷款申请页 | 默认内容与已列出的提示、操作外观 | `p16-loan-application`（内嵌状态／弹层） |
| `h024-loan-review-processing` | 提交成功／信审处理中页 | 授信与贷款申请 | 默认内容与已列出的提示、操作外观 | `p15-loan-status` |
| `h025-loan-rejection-default` | 信审拒绝页 | 授信与贷款申请 | 默认内容与已列出的提示、操作外观 | `p15-loan-status` |
| `h026-auto-loan-success-all-states` | 自动申贷成功页 | 授信与贷款申请 | 收款账户、分期计划、免息说明 | `p15-loan-status` |
| `h027-loan-disbursement-processing` | 放款处理中页 | 授信与贷款申请 | 默认内容与已列出的提示、操作外观 | `p15-loan-status` |
| `h028-repayment-list-default` | 还款列表页 | 还款 | 普通账单、逾期账单、无账单、展期入口；空状态插画 | 新工作区 `h028-repayment-list-default` v001（正式编号为 h028-repayment-list-default；旧 ID 归档追溯） |
| `h029-repayment-detail-all-states` | 还款详情页 | 还款／还款页 | 未逾期／逾期／已结清、计划与明细展开／收起、期次选择、优惠券状态、限时免息 | `p29-repayment-detail` |
| `o030-repayment-detail-amount-editor-all-states` | 还款金额编辑弹窗 | 还款／还款页 | 金额展示、金额错误、按钮禁用／可用 | `p29-repayment-detail`（内嵌状态／弹层） |
| `o031-repayment-detail-coupon-selector-all-states` | 还款优惠券选择弹窗 | 还款／还款页 | 空状态、可用／不可用、选中／未选中、不可用原因；空状态插画 | `p29-repayment-detail`（内嵌状态／弹层） |
| `o032-repayment-detail-interest-free-offer-open` | 限时免息弹窗 | 还款／还款页 | 默认内容与已列出的提示、操作外观 | `p29-repayment-detail`（内嵌状态／弹层） |
| `o033-repayment-detail-extension-guide-open` | 展期引导弹窗 | 还款／还款页 | 默认内容与已列出的提示、操作外观 | `p29-repayment-detail`（内嵌状态／弹层） |
| `h034-repayment-method-all-states` | 还款方式页 | 还款／还款方式 | 推荐／普通列表、更多方式展开／收起、方式选中／未选中、隐藏条目 | `p29-repayment-detail`（内嵌状态／弹层） |
| `o035-repayment-method-non-card-confirmation-open` | 非银行卡还款确认弹窗 | 还款／还款方式 | 默认内容与已列出的提示、操作外观 | `p29-repayment-detail`（内嵌状态／弹层） |
| `h036-bank-transfer-default` | 银行转账页 | 还款／还款方式 | 默认内容与已列出的提示、操作外观 | `p29-repayment-detail`（内嵌状态／弹层） |
| `h037-ussd-repayment-default` | `USSD` 还款页 | 还款／还款方式 | 默认内容与已列出的提示、操作外观 | `p29-repayment-detail`（内嵌状态／弹层） |
| `h038-repayment-processing` | 还款处理中页 | 还款 | 处理动画与状态说明 | `p38-repayment-processing` |
| `h039-extension-guide-default` | 展期说明页 | 还款／展期 | 默认内容与已列出的提示、操作外观；图文并茂，展示展期概念、使用步骤与费用说明 | `p39-extension-module` |
| `h040-extension-calculation-all-states` | 展期详情／展期试算页 | 还款／展期 | 天数选项、新旧日期、费用明细、有／无罚息、协议复选框 | `p39-extension-module`（内嵌状态／弹层） |
| `o041-extension-calculation-agreement-confirmation-open` | 展期协议确认弹窗 | 还款／展期 | 默认内容与已列出的提示、操作外观 | `p39-extension-module`（内嵌状态／弹层） |
| `o042-processing-toast-common-all-states` | 展期／还款处理中提示 | 还款／展期 | 展期处理中、还款处理中 | `p39-extension-module`（内嵌状态／弹层） |
| `h043-personal-center-default` | 个人中心 | 个人中心与账户管理 | 默认内容与已列出的提示、操作外观 | 新工作区 `h043-personal-center-default` v001（正式批准；原历史来源保留追溯） |
| `h044-personal-information-filled` | 个人信息页 | 个人中心与账户管理 | 已填写信息展示 | `p44-personal-information` |
| `h045-borrow-history-all-states` | 借款历史页 | 个人中心与账户管理 | `Successful`、`Fail`、`Processing` | `p45-borrow-history` |
| `h046-loan-detail-all-states` | 贷款详情页 | 个人中心与账户管理 | 分期详情、未放款／未逾期占位 | `p45-borrow-history`（内嵌状态／弹层） |
| `h047-transactions-all-states` | 交易流水页 | 个人中心与账户管理 | 成功／失败／处理中、无数据；空状态插画 | `p47-transactions` |
| `h048-transaction-detail-all-states` | 交易详情页 | 个人中心与账户管理 | 还款／放款类型、成功／失败／处理中 | `p47-transactions`（内嵌状态／弹层） |
| `h049-bank-account-list-default` | 银行账户列表页 | 个人中心与账户管理 | 默认内容与已列出的提示、操作外观 | `p49-bank-account` |
| `h050-bank-card-list-default` | 银行卡列表页 | 个人中心与账户管理 | 默认内容与已列出的提示、操作外观 | `p50-bank-card` |
| `h051-repayment-card-binding-all-states` | 绑定还款卡页 | 个人中心与账户管理 | 卡信息输入、验证说明、验证失败 | `p50-bank-card`（内嵌状态／弹层） |
| `h052-bank-card-pin-verification-all-states` | 银行卡 `PIN` 验证页 | 个人中心与账户管理 | `PIN` 输入、验证错误 | `p50-bank-card`（内嵌状态／弹层） |
| `h053-bank-card-phone-verification-all-states` | 银行卡手机号验证页 | 个人中心与账户管理 | 手机号输入、位数提示、号码错误 | `p50-bank-card`（内嵌状态／弹层） |
| `h054-bank-card-otp-verification-all-states` | 银行卡 `OTP` 验证页 | 个人中心与账户管理 | `OTP` 输入、接收号码、验证码错误、验证失败 | `p50-bank-card`（内嵌状态／弹层） |
| `o055-bank-card-verification-processing-all-states` | 还款卡验证中弹层 | 个人中心与账户管理 | 验证中动画 | `p50-bank-card`（内嵌状态／弹层） |
| `h056-coupon-list-all-states` | 优惠券列表页 | 个人中心与账户管理 | 可用／不可用分栏、待使用／使用中／已使用／已过期、未激活外观 | `p56-coupons` |
| `h057-feedback-all-states` | 用户反馈页 | 个人中心与账户管理 | 默认内容与已列出的提示、操作外观 | `p57-feedback` |
| `h058-feedback-history-all-states` | 反馈记录页 | 个人中心与账户管理 | 空状态、处理中／已完结、展开／收起、回复、满意／不满评价；空状态插画 | `p57-feedback`（内嵌状态／弹层） |
| `h059-about-us-all-states` | 关于我们页 | 个人中心与账户管理 | 默认内容与已列出的提示、操作外观 | `p59-about-us` |
| `h060-settings-all-states` | 设置页 | 个人中心与账户管理 | 默认内容与已列出的提示、操作外观 | `p60-settings` |
| `h061-account-closure-reminder-all-variants` | 注销提醒页（`App` 内／站外） | 个人中心与账户管理 | 默认内容与已列出的提示、操作外观 | `p61-account-closure-app`；`p61-account-closure-h5` |
| `h062-account-verification-app-all-states` | 账户验证页（`App` 内） | 个人中心与账户管理 | 手机号、`OTP`、发送入口、错误提示 | `p61-account-closure-app` |
| `h063-account-verification-h5-all-states` | 账户验证页（站外） | 个人中心与账户管理 | 手机号、图形验证码、`OTP`、错误提示 | `p61-account-closure-h5` |
| `h064-account-closure-confirmation-all-variants` | 注销确认页（`App` 内／站外） | 个人中心与账户管理 | 默认内容与已列出的提示、操作外观 | `p61-account-closure-app`；`p61-account-closure-h5` |
| `h065-account-closure-failure-h5-all-states` | 注销失败页（站外 `H5`） | 个人中心与账户管理 | 正在注销、有进行中贷款 | `p61-account-closure-app`；`p61-account-closure-h5`（App 为设计扩展，后端适用性待核） |
