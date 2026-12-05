# WorkBox 原站操作配置

在工作台设置文件同级放置 UTF-8 的 `原站操作配置.json`，重启 WorkBox 生效。没有该文件时使用现有原站布局和动作。配置无效时只暂停原站自动请求，仍可打开原站并使用 WorkBox 本地资料。

```json
{
  "version": 1,
  "locators": {
    "materialList": "matList",
    "materialPager": "matPager",
    "personalOnly": "matMine",
    "completedToggle": "matCompletedToggle",
    "refreshButton": "refreshApp",
    "refreshStatus": "refreshStatus"
  },
  "allowed_actions": ["reveal", "refresh-personal-worklist", "start-material", "complete-material"]
}
```

- `locators` 可只列页面改名的控件；输入项须是单个 HTML ID，不能写任意选择器或脚本。
- `allowed_actions` 分别是定位项目、刷新本人清单、设为进行中、设为已完成。可按需要删掉不允许的动作；不能新增未知动作。
- 账号、原站地址、请求保护、项目编号和负责人核对、状态变更后回读等校验不随配置解除。登录与写请求不接受新的域名或命令。
- 此次实现配置文件入口，不是任意网页自动化编辑器，也不改变原站登录方式。配置不同页面时先用测试页或只读动作验收，不从页面猜测控件和状态。
