# 路由与提交规则待确认记录

记录日期：2026-11-19。

状态：已记录，按用户要求留待后续确认。以下仅列问题，不补造答案，不改变现有设计或交互规格。

| 编号 | 场景 | 当前明确内容 | 后续确认问题 |
| --- | --- | --- | --- |
| F01 | startup 初始化 | 有进入权限页的演示转移 | 首次安装、已登录、冷启动、热启动分别进入何处？初始化失败/超时怎样恢复？ |
| F02 | permissions Agree / Refused | 有同意、拒绝及加载展示状态 | 是否等待系统授权结果？部分拒绝能否继续？拒绝后退出、停留还是进入其他页面？ |
| F03 | login → otp | 处理成功且短信已发送后展示 OTP | 哪种接口结果表示已发送？请求受理是否足够？发送失败如何恢复？手机号格式和校验规则是什么？ |
| F04 | OTP 验证成功 | 有验证码输入、验证中及错误展示状态 | 新用户、已有用户、资料未完成用户各去哪里？验证触发条件、重发及语音流程是什么？ |
| F05 | personal / working Next | personal → working → family 顺序明确，存在 ready 快照 | 哪些字段必填？怎样校验？什么时候步骤完成？不得以 ready 展示快照替代运行时判定。 |
| F06 | submission Submit | 进入 submitting；Cancel 返回 family 并保留资料 | 哪种结果算提交成功？成功后去哪里？失败怎样重试/保证幂等？提交中能否取消或返回？ |
| F07 | evaluation 倒计时/等待结束 | default / near-end 仍表示评估处理中 | 显示时机是什么？计时结束与真实评估结果如何关联？如何消失、超时恢复或改变首页状态？遮罩点击、系统返回和阻断策略是什么？ |

来源：interaction_document.json 的 flows、interactions、pendingProductConfirmation，以及本次讨论。完整字段、枚举、首页状态来源及范围外入口等问题仍以原交互文档为依据。

## evaluation 类型核对

evaluation 是首页调用的授信评估提示组件。当前 screen.html 是“首页背景 + 提示浮层”的完整展示快照，文件本身并不是纯组件模板。

判定依据：pages 中 prdId=O04、hierarchyLevel=4、callingPages 指向 H09/H10；evaluationOverlay 分区层级为 4；HTML 主体使用 role=dialog、aria-modal=true、aria-busy=true；原需求描述为授信处理中提示。

生成时应提取 evaluationOverlay 及必要遮罩/样式作为组件，背景由实际首页渲染，不另建 evaluation 业务路由。组件类型可以确定，但显示、结束、关闭和阻断策略仍待确认。pages.navigationBoundary 的通用关闭说明不能覆盖 O04-dismiss 中明确记录的未定关闭规则。
