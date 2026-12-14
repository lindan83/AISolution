Compose 接线契约

两个 builder 现在随 UI 源码生成 `ui_binding_manifest.json`。绑定分析保留稳定的 `pageId` / `eventId`，Compose 集成根据契约中的源文件、函数、参数与接收方法接线。页面名称、按钮文字和 ViewModel 类名不再是新契约路径的业务匹配规则。

运行参数不变。使用新版 app_builder.py 或 app_builder2.py 重新生成上游 UI，再运行 app_binding_assistant.py 和 app_binding_code_generator.py。首次生成会改变缓存指纹，旧代码缓存不会被当作新版契约产物复用。没有契约的已有产物仍走原来的兼容路径，契约报告注明 `legacy_compatibility`，不据此宣称业务接线完整。

身份保存与重命名

- 设计根目录的 `ui_binding_identities.json` 保存页面及事件 ID，应纳入版本管理。
- HTML 页面目录内的 `.ui_page_identity.json` 保存页面 ID。页面目录改名时保留此文件；同一页面所有状态共用一个 ID。
- 截图输入在图片旁保存 `<图片名>.ui_page_identity.json`。图片改名时一起移动、重命名其身份文件。
- 复制成新的业务页面时删除副本的身份文件，让 builder 分配新 ID。两个独立页面持有相同 ID 会报错。
- 仅修改页面限定的事件前缀（如 `consent.onLoad` → `disclosure.onLoad`）会保留事件 ID。修改组件名称或动作含义时，应在注册表 `events` 中增加新别名并保留原值；动作语义不同则分配新 ID。系统不会根据相似文案猜测它们属于同一事件。
- Kotlin 源文件、类名或字段名变化时重新生成契约里的 `source`、`sources`、接收方法与 `writes`，保留页面、事件 ID。持有稳定 ID 的绑定优先按 ID 匹配；旧绑定仅在别名唯一时兼容匹配。

契约示例

```json
{
  "schemaVersion": 1,
  "kind": "ui_binding_manifest",
  "pages": [{
    "pageId": "来自注册表的页面 UUID",
    "name": "disclosure",
    "aliases": ["consent"],
    "source": {
      "path": "app/src/main/java/example/DocumentPanel.kt",
      "symbol": "DocumentPanel",
      "modelParameter": "model",
      "modelType": "DocumentState"
    },
    "events": [{
      "eventId": "来自注册表的事件 UUID",
      "aliases": ["disclosure.onLoad", "consent.onLoad"],
      "trigger": {"kind": "onLoad"},
      "sources": {},
      "success": {
        "required": true,
        "actions": [{
          "kind": "call", "owner": "model", "method": "acceptDocument",
          "arguments": [{"source": "response", "type": "String"}],
          "effect": "state", "writes": ["documentText", "loading"]
        }]
      },
      "failure": {
        "required": true,
        "actions": [{
          "kind": "call", "owner": "model", "method": "documentFailed",
          "arguments": [{"source": "errorMessage", "type": "String"}],
          "writes": ["errorMessage", "loading"]
        }]
      }
    }]
  }]
}
```

接收方法必须存在、参数类型吻合、具有真实实现，并更新声明的状态字段；响应字段至少有一个被页面引用。`response` 是 SDK 解码后的 `primaryResponse`，不会再猜测 `data` 包装层。DTO 字段使用 `field` 指定，并核对 API manifest 和 Kotlin 实体；不支持的类型或不明确的业务规则报告 unresolved。

请求映射引用的 `state`、`route`、`form`、`computed`、`flow`、`paging` 键必须在事件 `sources` 中明确连接到真实模型成员。例如：

```json
{"state.mobile": {"kind": "member", "member": "mobile", "type": "String"}}
```

字典项使用 `kind: "mapEntry"` 并提供 `key`。computed 对应已经实现计算的模型属性，不允许在 JSON 中塞入任意 Kotlin 表达式。SDK 提供的 localConfig、device、session、cache 等来源继续由现有集成层管理。

按钮事件记录 `trigger: {"kind":"callback","method":"confirm"}`，输入事件记录 `trigger: {"kind":"onValueChange","method":"edit","argumentType":"String"}`。UI 使用实际的 `model::confirm` / `model::edit` 方法引用。接线保留本地方法调用，输入变化先更新模型再派发请求。onLoad 通过稳定事件 ID 的 LaunchedEffect 派发。多个 API 操作共享同一回调时需要明确编排成同一个绑定流程；无法证明执行场景时拒绝自动拼接。

导航结果通过 `owner: "screen"`、`effect: "navigation"` 调用页面签名中由宿主必传的回调。它验证回调存在和签名，不推测目标路由，也不证明宿主目的地与业务规则正确。

报告与失败处理

- builder 检查活动页面、明确候选接口事件的契约覆盖，并把必需事件集合保存为 `requiredEvents`。
- 集成输出 `ui_binding_contract_verification_report.json`，逐项记录身份、触发入口、参数来源、类型化结果和失败处理。
- 校验失败的页面保留诊断；无关页面的有效接线可以独立完成。
- 使用新契约时停用按页面名称猜测业务动作的 Compose 补全步骤。
- 集成结束及编译修复后重新审计实际源代码。删除回调、改变派发入口、遗漏必需事件，即使编译报告通过，也不能得到接线通过结论。
- 必需契约 unresolved 时，先写报告，再抛出 ValueError，阻止集成发布。应修复 UI 契约、实际接收方法或绑定映射后重跑。

这些检查是接线的静态证据；不会代替手机号校验规则、OTP 登录/注册结果分支、会话持久化、重复提交防护、真实接口及设备交互验证。尚未明确的业务规则必须补齐，不能由页面 ID 或编译成功推导出来。

验证

`tests/test_ui_binding_contracts.py` 覆盖目录/页面/类/字段/文案重命名、输入编辑保留、重复生成、类型错误、空接收方法、未写入状态、必需事件缺失，以及编译修复后回调消失时阻止发布。包含生成 Kotlin 的真实编译执行测试和本地集成入口测试（发布方法替换为测试桩）。

本次额外在 AlinCash 和 Anchorfin Compose 的临时工程副本中接入文档加载契约，两个工程均通过 `:app:compileDebugKotlin :app:assembleDebug --offline`。Anchorfin 副本补充了契约所需错误接收方法；原备份保持原样。这是单个接口接线和工程兼容性验证，不代表全部业务流程已端到端验证。
