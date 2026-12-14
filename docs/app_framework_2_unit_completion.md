# Compose Unit 完成结果契约

batch-5 的首页资料操作声明为 suspend () -> Unit，但共享接口、页面模型与事件清单采用无参完成方法和 arguments: []。原规划提示中的“completed Unit receiver”未明确 Kotlin 参数签名；操作属性物化器和集成消费者均要求一个显式 typed argument，批次无法仅通过修改页面修复这一冲突。

修复保持唯一协议：Unit 完成必须声明 {"source":"completed","type":"Unit"}，对应 Kotlin Unit 参数接收器及真实操作完成后的调用。空参数、response Unit、nullable Unit 和 completionSource/completionType 等替代字段均不能充当协议参数。所有操作共用结果类型校验，首页资料及 KYC 提交在属性物化前预检。报错携带 eventId/operationMember，明确要求同时修复元数据、模型方法签名及调用位置。

共享规划和页面生成/修复使用同一规则。新接口声明 typed receiver；保留接口中的无参 callback 可由页面模型的 override 委托到一个同名 Unit overload，typed overload 执行真实状态更新。这样保留上游文件归属，同时让事件及集成消费者使用固定的 typed receiver。首页的未绑定操作在设置 loading 前直接返回，绑定操作等待完成后调用 Unit receiver。

验证：423 项相关回归通过，包括新增 24 项 Unit 完成测试。测试覆盖完成参数的非法形式、非 Unit 返回类型保持、无参/typed overload 共存、仅修元数据仍失败、局部补丁保留共享文件及缺少真实操作调用。

八批次保留产物扫描发现 batch-6 的 KYC 提交存在同类空参数问题，本次统一规则同时覆盖它。内存中按固定协议修正 batch-5 与 batch-6 后，两者各自与共享源码合计 15 个文件通过完整 UI 源码契约校验。其余已完成批次的操作结果元数据通过统一校验。历史缓存没有改动；没有调用模型生成新 APP，没有执行新 APP 编译或设备运行。

更新分发包后以原参数加 --use-cache true 重跑。缓存必须匹配提示词指纹并通过当前协议和语义校验；变化阶段会生成或修复，旧缓存不会无条件提升为通过产物。
