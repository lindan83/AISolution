# `play_store_info.json` 填写说明

`play_store_info.json` 由用户侧准备，用于向合规检查工具提供 Google Play
商店信息和 Data Safety（数据安全）声明。查询和填写工作由用户侧完成，
合规检查过程不会自动查询 Google Play。

## 查询网页

将下面地址中的 `<PACKAGE_NAME>` 替换成应用包名：

- 应用详情页：
  `https://play.google.com/store/apps/details?id=<PACKAGE_NAME>&hl=en&gl=US`
- Data Safety 页面：
  `https://play.google.com/store/apps/datasafety?id=<PACKAGE_NAME>&hl=en&gl=US`

例如，包名为 `com.hypera.zambia.quick` 时：

- `https://play.google.com/store/apps/details?id=com.hypera.zambia.quick&hl=en&gl=US`
- `https://play.google.com/store/apps/datasafety?id=com.hypera.zambia.quick&hl=en&gl=US`

建议保留 `hl=en&gl=US`，以便将页面中的英文分类名称原样填写到 JSON。
不同地区、应用版本、用户年龄或发布时间可能导致页面内容不同，应以审核时
实际使用版本对应的 Play Console 声明为准。

## 准备方法

1. 新建一个 UTF-8 编码的 `play_store_info.json` 文件。
2. 从 Android 项目的 Gradle 配置或 Manifest 确认包名，并打开应用详情页。
3. 从详情页填写应用名称、开发者和隐私政策地址。
4. 打开 Data Safety 页面，分别展开 `Data collected` 和 `Data shared`
   下的每一个分类。
5. 将页面显示的分类、数据类型和用途逐项写入 JSON，不要根据应用功能自行
   推测或补充页面未声明的项目。
6. 检查 JSON 语法正确后，将文件和待检查的 Android 应用代码一起提供给
   合规检查方。

## 顶层字段

| 字段 | 是否必填 | 内容来源 | 填写规则 |
| --- | --- | --- | --- |
| `schema_version` | 是 | 固定值 | 当前必须填写整数 `1`。不要根据应用修改。 |
| `package_name` | 是 | Gradle、Manifest 或 Play URL | 应用包名，例如 `com.example.app`。必须与被审核项目一致。 |
| `is_published` | 是 | Google Play 或 Play Console | 已在 Google Play 发布填写 `true`；未发布填写 `false`。仅仅在某个地区无法访问不能直接判定为未发布。 |
| `title` | 否 | 应用详情页 | Google Play 展示的应用名称；无法获取时填写 `null` 或省略。 |
| `developer` | 否 | 应用详情页 | Google Play 展示的开发者名称；无法获取时填写 `null` 或省略。 |
| `privacy_policy_url` | 否 | 应用详情页的 Privacy policy 链接 | 填写完整 URL；没有或无法获取时填写 `null` 或省略。 |
| `data_safety` | 是 | Data Safety 页面或 Play Console | 对象，必须同时包含 `data_collected` 和 `data_shared`。 |

## `data_safety` 字段

### `data_collected`

填写 Data Safety 页面 `Data collected` 下列出的数据。数组中的每个元素
表示一个数据分类，例如 `Personal info`、`Financial info` 或
`Device or other IDs`。

### `data_shared`

填写 Data Safety 页面 `Data shared` 下列出的数据，结构与
`data_collected` 相同。如果页面明确显示没有与其他公司或组织共享数据，
填写空数组 `[]`。

### 分类和数据类型

```json
{
  "category": "Personal info",
  "types": [
    {
      "type": "Email address",
      "purposes": [
        "App functionality",
        "Developer communications"
      ],
      "optional": false
    }
  ]
}
```

| 字段 | 是否必填 | 填写规则 |
| --- | --- | --- |
| `category` | 是 | Data Safety 页面显示的数据分类名称，建议原样使用英文。 |
| `types` | 是 | 此分类下的数据类型数组。即使只有一种数据，也必须使用数组。 |
| `type` | 是 | 具体数据类型，例如 `Name`、`Contacts`、`Crash logs`。 |
| `purposes` | 是 | 页面为该数据类型列出的用途数组，例如 `App functionality`、`Analytics`。不得合并为一个字符串。 |
| `optional` | 否 | 页面显示收集是可选的时填写 `true`；未显示可选标记时填写 `false`。共享数据没有相关信息时可以省略该字段。 |

同一分类下的多个数据类型应放在同一个 `types` 数组中，不要为每个数据类型
重复创建分类。

## 完整结构模板

以下模板中的大写占位文本和示例数组都需要替换为目标应用的实际信息：

```json
{
  "schema_version": 1,
  "package_name": "PACKAGE_NAME",
  "is_published": true,
  "title": "APP_TITLE",
  "developer": "DEVELOPER_NAME",
  "privacy_policy_url": "https://example.com/privacy",
  "data_safety": {
    "data_collected": [
      {
        "category": "Personal info",
        "types": [
          {
            "type": "Email address",
            "purposes": ["App functionality"],
            "optional": false
          }
        ]
      }
    ],
    "data_shared": []
  }
}
```

如果应用尚未发布，无法从公开 Google Play 页面获取声明，可先使用以下内容：

```json
{
  "schema_version": 1,
  "package_name": "PACKAGE_NAME",
  "is_published": false,
  "title": null,
  "developer": null,
  "privacy_policy_url": null,
  "data_safety": {
    "data_collected": [],
    "data_shared": []
  }
}
```

如果应用已在 Play Console 中配置但尚未公开发布，优先根据 Play Console 中
准备提交的 Data Safety 声明填充两个数组，而不是推测数据内容。

## 用户需要修改与不需要修改的内容

固定不变：

- JSON 的字段层级和数组结构。
- `schema_version` 当前固定为 `1`。
- Google Play 查询地址的基本格式。

需要针对每个应用修改：

- `package_name`、`is_published`、`title`、`developer`。
- `privacy_policy_url`。
- `data_collected` 和 `data_shared` 中的全部分类、数据类型、用途和可选状态。

## 提交检查

请向合规检查方提供：

- 待检查的 Android 应用源代码。
- 根据目标应用实际 Google Play 声明填写的 `play_store_info.json`。

不要把其他应用的示例数据直接用于当前应用。检查结果会指出应用代码行为与
Google Play 声明之间可能存在的不一致项。
