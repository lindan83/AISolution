# 上游交互交付评估

**结论**　暂缓生成，待上游补齐

评估文件为 `interaction_document.json`。

交付包含 8 页面、6 组件、53 状态、112 动作。

## 阻断项（9）

- **分支条件** · `I-h003-phone-number-all-states-phone-submit`　h003-phone-number-all-states::submitting, h003-phone-number-all-states::formatError, h003-phone-number-all-states::submitFailure, h004-otp-verification-all-states::smsLogin, h004-otp-verification-all-states::smsRegister 缺少可区分的结果条件。请分别说明什么结果选择哪个状态。
- **分支条件** · `I-h004-otp-verification-all-states-otp-verify`　h004-otp-verification-all-states::verifying, h004-otp-verification-all-states::codeError, h011-supplement-info-all-states::default 缺少可区分的结果条件。请分别说明什么结果选择哪个状态。
- **分支条件** · `I-o008-home-loan-confirmation-all-states-agreeButton`　o008-home-loan-confirmation-all-states::permissionValidation, o009-home-permission-settings-open::permissionDeniedTwice, o010-home-gps-prompt-all-states::gpsPrompt 缺少可区分的结果条件。请分别说明什么结果选择哪个状态。
- **资源版本** · `approved/stage2_screens/h007-home-all-states/screen.html`　实际 SHA-256 与交付清单不一致。请确认交付版本后再同步清单。
- **资源版本** · `approved/stage2_screens/h011-supplement-info-all-states/screen.html`　实际 SHA-256 与交付清单不一致。请确认交付版本后再同步清单。
- **资源版本** · `approved/stage2_screens/o008-home-loan-confirmation-all-states/screen.html`　实际 SHA-256 与交付清单不一致。请确认交付版本后再同步清单。
- **资源版本** · `approved/stage2_screens/o009-home-permission-settings-open/screen.html`　实际 SHA-256 与交付清单不一致。请确认交付版本后再同步清单。
- **资源版本** · `approved/stage2_screens/o010-home-gps-prompt-all-states/screen.html`　实际 SHA-256 与交付清单不一致。请确认交付版本后再同步清单。
- **资源版本** · `approved/stage2_screens/o012-supplement-info-exit-retention-open/screen.html`　实际 SHA-256 与交付清单不一致。请确认交付版本后再同步清单。

## 需人工核对（5）

- **分支条件** · `I-h002-permission-all-states-reading-scroll`　h002-permission-all-states::default, h002-permission-all-states::scrolled 缺少可区分的结果条件。请分别说明什么结果选择哪个状态。
- **滚动目标** · `I-h002-permission-all-states-reading-scroll`　动作引用文本节点。请核对实际滚动容器和随滚动而变化的控件。
- **分支条件** · `I-h004-otp-verification-all-states-channel-switch`　h004-otp-verification-all-states::voice, h004-otp-verification-all-states::smsRegister 缺少可区分的结果条件。请分别说明什么结果选择哪个状态。
- **分支条件** · `I-h004-otp-verification-all-states-send-or-resend`　h004-otp-verification-all-states::sending, h004-otp-verification-all-states::sendFailure, h004-otp-verification-all-states::cooldown, h004-otp-verification-all-states::resendReady 缺少可区分的结果条件。请分别说明什么结果选择哪个状态。
- **滚动目标** · `I-o008-home-loan-confirmation-all-states-notices-scroll`　动作引用文本节点。请核对实际滚动容器和随滚动而变化的控件。

本报告检查结构化条件、控件引用和本地文件。真实服务结果、业务条件是否穷尽、CSS 最终渲染及原生运行效果需另行验收。
