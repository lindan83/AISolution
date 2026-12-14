# VyndrelLoan 业务集成需求参考文档

> 本文档供 `app_binding_assistant.py` 读取，用于在非交互式 XXL_JOB 流程中生成页面事件与 API 的候选绑定关系。产品经理/APP 开发可以用自然语言维护本文档，不需要编写 JSON/DSL。

## 1. 应用目标

VyndrelLoan 是贷款类 APP，核心流程包括：首次启动权限声明、手机号登录/注册、OTP 验证、密码登录、KYC 资料提交、借款申请、首页状态展示、还款、贷款记录、资金流水、个人中心和设置。

## 2. 全局规则

- 所有需要登录态的页面，如果本地没有有效 token，应跳转 `mobile_input`。
- 接口失败时默认 toast 接口返回的错误信息；如果接口没有 message，则显示通用错误提示。
- 登录或注册成功后需要保存 token、userId、手机号等登录态信息。
- 退出登录时清除本地 token、用户信息、首页缓存，并清空路由栈跳转 `mobile_input`。
- 日期格式统一使用 `yyyy-MM-dd`。
- 列表页默认第一页加载；下拉刷新重置为第一页；上拉加载更多请求下一页。
- 借款、还款、KYC 提交成功后需要刷新 `home` 的贷款状态。

## 3. 页面流程与 API 意图

### splash

- APP 冷启动后展示 2 秒。
- 首次启动跳转 `permission`。
- 非首次启动跳转 `mobile_input`；如果已有有效登录态，也可以直接跳转 `home`。
- 无业务接口。

### permission

- 用户点击 Continue/同意后记录首次启动已完成。
- 触发系统权限申请，然后跳转 `mobile_input`。
- 无业务接口。

### mobile_input

- 用户输入 9 位手机号，点击确认。
- 手机号不足 9 位时仅本地 toast，不调用接口。
- 手机号合法时调用“检查手机号是否已注册”接口。
- 已注册跳转 `login_by_otp` 或 `login_by_password`。
- 未注册跳转 `register`。

### login_by_otp

- 进入页面后自动发送登录 OTP，并开始 60 秒倒计时。
- 点击 Resend 再次发送登录 OTP。
- 输入 4 位 OTP 后自动调用 OTP 登录接口。
- 登录成功保存登录态，清空路由栈并跳转 `home`。

### login_by_password

- 用户输入密码后点击 Login。
- 调用密码登录接口。
- 登录成功保存登录态，清空路由栈并跳转 `home`。
- 点击 Forget password 跳转 `reset_password_otp`。
- 点击 OTP Login 切换到 `login_by_otp`。

### register

- 进入页面后自动发送注册 OTP，并开始 60 秒倒计时。
- 点击 Resend 再次发送注册 OTP。
- 输入 4 位 OTP 后自动调用注册 OTP 验证接口。
- 验证成功跳转 `register_set_password`。

### register_set_password

- 用户输入密码、确认密码，并勾选协议后点击 Register。
- 调用注册接口。
- 注册成功保存登录态，并跳转 `kyc`；如果产品要求跳过 KYC，也可以直接跳转 `home`。

### reset_password_otp

- 从 `login_by_password` 点击 Forget password 进入。
- 进入页面后自动发送重置密码 OTP。
- 输入 4 位 OTP 后自动调用重置密码 OTP 验证接口。
- 验证成功跳转 `reset_password_new_password`。

### reset_password_new_password

- 用户输入新密码和确认密码后点击 Confirm。
- 调用重置密码接口。
- 成功后清空重置流程页面栈并跳转 `login_by_password`。

### home

- 进入 Quick Tab 时调用首页贷款状态接口。
- `no_loan` 状态点击 Check my credit：调用授信/资格检查接口，成功后跳转 `loan_apply`。
- `amount_due` 或 `overdue` 状态点击 Repay Now：携带当前 loanId/paymentId 跳转 `loan_repay`。
- `reviewing`、`disbursing`、`rejected` 状态仅展示状态信息，必要时定时或下拉刷新重新请求首页状态。

### kyc

- 进入页面后加载已有 KYC 资料或草稿。
- 用户填写 Personal Information、Working Information、Family Information。
- 点击提交按钮后调用 KYC 提交接口。
- 成功后跳转 `home` 或 `loan_apply`。

### loan_apply

- 进入页面后加载借款申请配置，包括可借额度、期限、费率、费用、到账账户。
- 用户修改金额或期限时刷新费用试算；如果存在试算接口则调用，否则本地计算。
- 点击 Apply Now/Submit 后调用借款申请提交接口。
- 成功后跳转 `home` 并展示审核中状态。

### loan_repay

- 进入页面后根据 loanId/orderId 查询还款详情和还款方式。
- 用户选择还款方式后点击 Repay。
- 调用还款提交接口或创建还款订单接口。
- 成功后返回 `home` 并刷新首页贷款状态。

### personal

- guest 状态不请求用户接口，点击登录入口跳转 `mobile_input`。
- logged 状态进入页面后请求用户信息摘要。
- 点击用户信息区域跳转 `personal_detail`。
- 点击 Borrow History 跳转 `borrow_history`。
- 点击 Transaction List 跳转 `transaction_list`。
- 点击 Settings 跳转 `setting`。
- 点击 About 跳转 `about`。

### personal_detail

- 进入页面后请求用户个人资料详情。
- 如果有编辑入口，跳转 `kyc` 或资料编辑流程。

### borrow_history

- 进入页面后按默认日期范围和第一页请求贷款历史列表。
- 日期范围变化、下拉刷新、上拉加载更多都会重新请求或追加列表。
- 点击列表项携带 loanId/orderId 跳转 `borrow_history_detail`。

### borrow_history_detail

- 进入页面后根据 loanId/orderId 请求贷款记录详情。

### transaction_list

- 进入页面后按默认日期范围和第一页请求资金流水列表。
- 日期范围变化、下拉刷新、上拉加载更多都会重新请求或追加列表。
- 点击列表项携带 transactionId 跳转 `transaction_detail`。

### transaction_detail

- 进入页面后根据 transactionId 请求资金流水详情。

### setting

- 点击 Change Password 跳转 `reset_password_otp`。
- 点击 Delete Account 弹出确认框，确认后打开官网销户 H5。
- 点击 Logout Out 弹出确认框，确认后优先调用登出接口；如果没有登出接口，则只清理本地登录态。

### about

- 只处理外部跳转和系统能力，不调用业务接口。

## 4. 期望输出

`app_binding_assistant.py` 读取本文档后，应输出 API 绑定建议：

- 页面加载事件对应的候选接口。
- 按钮点击、下拉选择、列表刷新、列表加载更多对应的候选接口。
- 请求参数从页面状态字段、页面参数、登录态、本地缓存中的映射建议。
- 成功后的状态更新、toast、导航目标建议。
- 每条建议需要给出置信度和匹配原因，供后续任务或人工审核。
