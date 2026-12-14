# KYC 退出确认本地导航验证

关闭控件 retentionClose 的派生动作带有 kycExit，并被解析为 execution=local、routeType=pop。之前 Activity 仅关闭弹窗再调用 callbacks?.onExitKyc，宿主未安装该回调，因此没有导航效果。

当前修复：继续填写只调用 setRetentionOpen(false)；关闭按钮通过 ::exitKycLocally 调用页面自己的本地退出方法，再调用已有 KycActivityStack.exit。资料加载/提交的业务插槽保持原实现。当前表单是流程入口，实际调用既有首页兜底规则，而不是返回登录/调试页。

Android Views 生成方法用 @builder2-local-navigation 记录交互 ID；生成及修复候选检查方法的具体本地导航效果、真实关闭控件/弹窗构造回调绑定，交付前检查实际工程。相关提示按平台限定，不把 Activity 规则施加到 Flutter。

## 验证结果

- 310 项相关回归通过。
- 当前工程 assembleDebug 成功。
- 设备上点击 KYC 页返回按钮打开退出确认弹窗。
- 点击 Continue 后弹窗消失，仍在 KYC 页，当前可见字段值保持一致。
- 再打开弹窗点击 × 后离开 KYC 页，首页 Apply 可见且被选中。
- APP 进程保持运行。

已验证 APK SHA-256：`a2ae2c0ad05a7d6d54329844aeed3ca705b744532d1a51270ec2176f987a0e48`。
