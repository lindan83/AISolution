# Compose 本地滚动初始化

本次失败的权限页面 onLoadNotice 设置 loading，并在 viewModelScope.launch 中调用 noticeScrollState.scrollTo(0)。它没有加载适配器或接口，也没有伪造结果。原校验把任何 launch 都视为越权，因此误判了合法的本地 UI 初始化。

修复使用固定 LOCAL SCROLL RESET v1：模型直接继承来源明确的 AndroidX ViewModel，使用正确导入的 viewModelScope/launch、默认上下文；协程只包含一个对原生 ScrollState 属性的 scrollTo(0)。属性必须是以原生 ScrollState(0) 构造的不可变模型成员。检查实际 AST、导入和局部变量绑定，拒绝同名类型或对象、局部变量遮蔽、后台上下文、辅助操作、延时、接口调用及结果接收器。局部模型辅助方法沿源码调用关系执行同样校验。

规划和生成提示同步这一规则；宿主分发、固定 files 响应协议、typed 结果接收器、有限重试和缓存校验均保留。

验证：465 项相关回归通过，其中新增 42 项本地滚动初始化测试。两份实际 batch-2 rejected 完整产物各与共享源码合计 17 个文件通过完整 UI 源码契约校验；已有 batch-2.json 合计 18 个文件也通过。缓存字节未改动。本次未调用模型生成新 APP，未执行新 APP 编译或设备运行。
