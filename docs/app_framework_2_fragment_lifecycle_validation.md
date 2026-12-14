# Main-tab Fragment 生命周期修复验证

生成的 Builder2MainContainerActivity 在 showTab 中先调用 bindContent，通过 ViewModelProvider(fragment) 获取模型，然后才 add/commitNow。新 Fragment 尚未附着，启动三个页签均可能抛出 Can't access ViewModels from detached fragment。编译只能检查类型，不能识别这类运行时顺序错误。

框架提供固定的 attachMainContentFragment：同步 add、将 maxLifecycle 限制为 CREATED、commitNow。主容器先执行该函数，再绑定 Fragment 作用域的模型、输入和回调，最后 show 并推进到 RESUMED。主线程的页面绑定立即安装字段，后台调用才使用 Handler。重复绑定主容器状态时移除其旧观察者，防止累积。

生成源码、修复候选和最终工程都会校验附着边界。错误顺序、错误 Fragment、条件/注释附着调用、跨分支调用、伪造已有 Fragment 查询，以及修改框架附着函数均被拒绝。

## 验证结果

- 302 项相关回归通过。
- 当前工程 assembleDebug 成功，生成 Debug APK。
- 在连接的 Android 设备上，从调试页面索引分别打开 Home/Apply、Repay、Personal 均正常显示。
- 主页首次打开后切换 Repay、Personal 正常；独立启动测试使用 force-stop 后重新打开索引，未清除 APP 数据。
- 重复执行 Apply → Personal → Repay → Apply，四步均有正确的 SELECTED 页签与页面控件。
- APP 进程保持运行；验证期间的 crash 缓冲区没有新的 detached Fragment 异常。

已验证 APK SHA-256：`d16a64959260b9d7f261f9142f16c87f29e827cd487cc630b60355ee000289b8`。
