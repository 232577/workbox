# 「这是家」联动迁移与主线验收

C++ 桌面端在功能验收后合入现有 `main`。原站联动纳入正式版验收。个人项目和团队交件沿用现版的账户、任务、文件和回执边界。

## 现版工作流程

| 方式 | 待办和绑定 | 交付与回读 |
| --- | --- | --- |
| 只登录「这是家」材料账号 | 导入本人待制作、进行中和预审退回的项目。按原站账号和任务号绑定。多个同名任务由用户核对。 | 个人项目先完成本地归档并记录待回写，再向原站提交该任务的材料状态。原站只接收状态。 |
| 同时核对办公室账号 | 按两处账号和任务核对本人负责的项目。 | 办公室接收 Word 原件并通过取件入口读回校验。确认原件一致后，再更新对应原站任务，分别显示两处结果。 |

现版操作入口和用户可见限制见 [团队交件文档](../../docs/TEAM-DELIVERY.md)。

## C++ 实现选型

- Qt Widgets 继续负责项目界面。Qt Core 提供 JSON 解码、Unicode 处理和 SHA-256；SQLite 沿用现有项目绑定和交付队列表结构。
- 原站浏览器首选 Qt WebEngine。复用现版已测试的同源操作规则、脚本隔离与身份核对。匿名试验采用无持久配置；正式迁移还需达到现用版的会话恢复、用户主动保存账号时的原生表单登录，以及失败后手动登录的对等要求。[浏览器会话配置](https://doc.qt.io/qt-6.8/qwebengineprofile.html) · [脚本执行环境](https://doc.qt.io/qt-6.8/qwebenginescript.html) · [Windows 部署要求](https://doc.qt.io/qt-6.8/qtwebengine-deploying.html)
- 浏览器移植先采用匿名本地站点，验证凭据只留在浏览器会话、限于原站来源和身份。正式构建单独核对 WebEngine 子进程、运行库、资源和中英文包，并比较打开联动前后的启动与内存占用。

## 迁移进度

| 阶段 | 合并前的验收 |
| --- | --- |
| 原站数据和本地绑定 | 解码已核对的账户与任务快照。稳定识别有效任务号、状态和观察版本。同一批快照发现重复或不完整记录时拒绝整个结果。用既有数据库只读展示无歧义的项目绑定。 |
| 登录、账户校验和待办 | 以现有读取规则从登录页面取得当前身份，验证账号切换、原站会话撤销、跨来源跳转拒绝和本人任务范围。后台读取时保留用户原站当前操作。 |
| 导入与绑定 | 遵循当前个人模式开关和三类活跃状态。绑定以原站账号和任务号为键，对既有项目及别名、重复名称、归档、合并和历史任务逐项回归。重复读取不会生成重复项目。 |
| 交付回写 | 本地归档、交付事件和待回写项一起提交。校验同一账号、任务、标题、阶段和对应本地交付事件；提交后回读同一任务的结果。超时或状态未知时保留待核对记录，先回读再决定后续动作。覆盖团队交件原件校验。 |
| 发布验收 | 匿名端到端覆盖个人和团队两条链路。同一来源数据验证旧数据库升级、原地安装、回退及真实工作站登录和状态回读。 |

本阶段已用匿名输入验证待办解码、Python 兼容的观察版本摘要及旧库绑定。所选项目的详情显示本地保存的任务编号与账号。[原型的匿名测试画面](project-window.png)

本阶段的快照解码以现版浏览器已核对的账户和本人待办为输入。返回任务中的负责人文字只供显示，后续 C++ 浏览器接入仍需在原站会话内核对真实账号、负责人和会话变化。个人项目的导入、绑定写入和交付队列依次移植后，再进行联动验收。

首次本机绑定试验 `cpp_original_site_existing_identity` 只读取匿名数据库副本，复用现有项目绑定与合并视图。原站项目改名后仍按账号和任务编号识别原项目；同名、换负责人、已锁定项目或合并冲突不自动绑定其他项目。原件、目录及历史交付记录由测试读回确认不变。该试验不创建项目，后续写入必须先验证副本事务、手动与后台同步的竞争，以及目录创建失败后的同编号重试。

## 原站操作配置与 Python 主线候选共用

以 [主线配置候选](https://github.com/232577/workbox/pull/178) 的版本 1 格式为兼容基准，不另造第二份配置。只允许六个已约定的 HTML ID 和明确的操作枚举；不能在配置写网址、请求头、账号、任意选择器或脚本。未知版本、重复字段、重复 ID、未知动作或配置无法读取时，禁止自动操作，但不影响本地材料。如果没有配置则保留默认值。

不要仅把配置交给 Qt 的对象解析器再做字段白名单：此时已经无法可靠区分重复对象键。下一实现候选使用 [nlohmann/json 的解析回调](https://json.nlohmann.me/features/parsing/parser_callbacks/) 在对象构建前拒绝重复键，同时检验 UTF-8、整数版本、文件上限、各角色使用的独立 ID；依赖须固定版本、校验来源及许可证，不给整个原站引入新的脚本执行能力。未接入前保持自动操作关闭，不把配置读取当作已接通网站。

验收先复用 Python 候选的字段及失败样本，在 Windows 匿名测试页验证：换过 ID 的控件仍能读取本人清单；重复控件、账号无效、材料归属变化或未知页面不返回可用待办。随后核对原站当前页面无被抢占、同一任务读取无重复。真实登录、状态回写、回读和发布验收必须独立，不用试点读操作代替。

已在 Windows 用 MSVC C++20 编译独立的 `experiments/original_site_profile_probe.cpp`（不接浏览器、不执行动作）。使用 nlohmann/json 3.12.0（MIT），[固定源码](https://github.com/nlohmann/json/tree/55f93686c01528224f448c19128836e7df245f72) 的 `single_include/nlohmann/json.hpp` 与官方发布附件一致，SHA-256 为 `aaf127c04cb31c406e5b04a63f1ae89369fccde6d8fa7cdda1ed4f32dfc5de63`。构建试验时，将经核验的头文件放在隔离目录的 `include/nlohmann/json.hpp`，给编译器指定该 `include` 目录；不纳入默认构建、不随客户端分发。

使用 `-DWORKBOX_CPP_PROFILE_INCLUDE=<经核验的 include 目录>` 显式构建 `original_site_profile_probe`，CMake 会比对头文件的 SHA-256。默认构建不引入此依赖。运行 `python desktop-cpp/experiments/test_original_site_profile_parity.py <probe.exe> <含 Python 对照提交的仓库>`。对照 #178 的 151 条输入接收、拒绝和归一化字段一致（10 条接收、141 条拒绝）；其中含转义重复键、重复控件 ID、BOM、非法 UTF-8、8 KiB 边界和尾随 NUL。

原生模块还区分配置缺失、有效、无效和无法读取。仅明确缺失时使用默认配置；空路径、目录、读失败以及显式无效配置均不提供网页操作权限。本地功能不变。一次测试操作采用同一份配置，在启动新的网页会话前重新读取。配置模块仍未连接桌面应用或正式站点。

另有混合验收 `experiments/test_original_site_profile_browser.py`：配置从 C++ 探针输出，浏览器沿用 #178 的 Python Qt WebEngine 网关，只连接匿名本机站点。设置 `WORKBOX_PROFILE_PROBE` 为探针路径，`WORKBOX_PROFILE_REFERENCE` 为对照仓库路径，再用有 PySide6 WebEngine 的 Python 执行 `python -m pytest desktop-cpp/experiments/test_original_site_profile_browser.py`。默认、匹配及重复控件各验证刷新和翻页；仅匹配配置实际刷新一次、翻页一次并定位到正确任务编号。本人任务范围独立检查，保留“只看我的”，状态 POST 为零。此验收不代表浏览器已接入 C++ 应用。

### 原生浏览器离线试验

官方 [Qt 6.8.3 MSVC x64 WebEngine 扩展](https://download.qt.io/online/qtsdkrepository/windows_x86/extensions/qtwebengine/683/msvc2022_64/) 不在基础 SDK 的下载目录。已在 Windows 用官方 Qt Base、Declarative、Positioning、WebChannel 与 WebEngine 的 6.8.3 x64 包，在隔离目录按官方公布的 SHA-256 逐个校验后解包。未安装系统组件，未更改本机运行版本。

用隔离 Qt SDK 作为 `CMAKE_PREFIX_PATH`，设置 `WORKBOX_CPP_WEBENGINE_PROBE=ON`、`WORKBOX_CPP_BUILD_GUI=OFF`、`WORKBOX_CPP_PROFILE_INCLUDE`，构建 `native_webengine_probe`。测试进程将 SDK 的 bin、plugins 与 QtWebEngineProcess 指向同一版本；可用 `QT_QPA_PLATFORM=offscreen` 跑 `python desktop-cpp/experiments/test_native_webengine_probe.py <probe.exe>`。4 个用例通过：匹配自定义 ID 时读到匿名任务 201；默认或错误 ID 读不到该节点；无效配置不启动页面。页面由内嵌数据生成，请求拦截器不允许外部资源，浏览器配置不持久化，也没有账号、提交或状态写入。下一步是原生进程在匿名本机站点独立验证账号和任务范围，而不是直接接通线上站点。

### 原生浏览器匿名本机站点试验

原生本机站点试验可用同一隔离 SDK 构建 `native_webengine_loopback`，再运行 `python desktop-cpp/experiments/test_native_webengine_loopback.py <probe.exe>`。十个 Windows 用例已验证：同名任务只读本人有效项，默认或重复 DOM 控件不误定位，过期、切号、会话版本变化、页面账号不符和重复任务编号不返回可用数据；换端口跳转、页面尝试 POST 或访问其它来源均未触发服务端请求。这里只有匿名只读，并未打开正式站点，也不代表已迁移客户端登录和同步。

### 登录恢复与自动同步的发布门槛

保存账号重登先用 `cpp_saved_login_decision_contract` 验收无副作用的决策逻辑：未主动保存不自动填表，已登录本人不重复提交，表单已被手填、账号不符或页来源未核实均不提交。到实际发送前必须重新确认仍是空表单，一次授权只能提交一次；发送后重新核对账号。手动接管及超时后丢弃旧回调。此试验不接浏览器、不读凭据、不执行登录或状态写入；正式切换账号前的登出、保存信息移除语义和 Windows 旧版设置的升级/回退另行验收。

另用 `cpp_optional_native_login_form` 跑真实 Qt 浏览器和独立匿名表单。此试验仅在本机临时测试站接收虚构账号的一次提交，验证未保存、已登录、其他账号、草稿、超时、成功、拒绝、回读错账号及跨来源跳转。不允许写入项目，不读 Windows 凭据；原有待办读取探针不提供提交入口。

匿名会话恢复试验使用 `test_native_webengine_session.py`（或 CTest 的 `cpp_optional_native_webengine_session_recovery`）。每次启动都是独立 C++ 进程；一次性测试站只发匿名持久 Cookie。正常退出后仅同一临时配置、同一测试端口可恢复；全新配置、无痕进程、不同端口及服务端撤销均读不到任务。参见 [Qt 的持久会话配置](https://doc.qt.io/qt-6.8/qwebengineprofile.html#persistentCookiesPolicy-prop)。此试验不验证正式 HTTPS 登录、保存密码、跨重启安装目录或正常桌面启动流程。

网页定位 JSON 和浏览器数据目录分别验收。保持同一个浏览器数据目录和同一个测试站，改网页列表控件 ID 且不再发 Cookie：旧定位找不到控件，但登录没有失效；只改 JSON 后能找到新控件。无效 JSON 不访问测试站，恢复有效配置后会话仍可用。换浏览器数据目录则不能恢复原登录，即使定位配置有效。

补测不带过期时间的会话 Cookie：在各自隔离的测试目录中，Qt 的 `AllowPersistentCookies` 在正常退出后不恢复此 Cookie，现用版采用的 `ForcePersistentCookies` 可恢复，但服务端撤销后仍不能读取待办。对齐选项仅用于匿名试验，不改变现用版配置或新应用默认值。已保存账号表单登录另验。

Windows 隔离看板的 `cpp_optional_native_webengine_board_recovery` 同时覆盖无痕及已登录两条链路。先由独立进程取得测试会话，退出后启动看板；站点首次响应 503，恢复后不再下发登录 Cookie，并提供一项新待办。点击一次重试即在同一窗口自动刷新只读列表，源项目状态、选择以及数据库均不变。已验证同名不同编号、重复刷新、切换匿名身份和合法空清单，尚未将线上待办导入项目库。

`cpp_original_site_existing_identity` 默认只读。显式写入模式仅接受带专用标记的匿名数据库副本，每次处理一条本人已绑定的待制作任务，只更新绑定的观察标题和版本。期望版本不符不覆盖；并发重放只写一次。同名、改派、已锁定和绑定歧义不会写入。项目名称、目录、交付历史和源库不变。该试验不是正式同步，也不以过滤后的任务列表判断任务是否缺席。

同一试验的只读缺席计划用模拟清单覆盖当前账号、同一登录代次、任务归属、全量范围以及页数和记录数匹配。合法空清单只列出当前账号待核对的绑定；已完成或其他状态仍算原站有此任务。断线、分页不全、切号、登录失效、账号不符或重复号不生成计划，不读写生产数据。模拟的完整性证据不等于原站接口已经具备这些保证。

Windows 上可运行 `python desktop-cpp/experiments/test_native_webengine_portable.py <隔离 Qt SDK> <构建目录> <新输出目录>`，用官方 `windeployqt` 备齐依赖，再移动试验包，用只有系统目录的 PATH 重跑匿名登录和看板测试。使用相对路径配置浏览器子进程、资源、插件、语言包，并核对关键文件与 SDK 散列一致。故意拿掉试验包的子进程时，由探针启动预检报错，不借用 SDK 中的程序。参考 [Qt WebEngine 部署说明](https://doc.qt.io/qt-6.8/qtwebengine-deploying.html)。试验仍使用宿主 Windows 已有的 VC 运行库，未验证干净系统、真实登录或正式安装。

以现用版 v1.0.0.20261205.1 的[会话恢复](https://github.com/232577/workbox/blob/v1.0.0.20261205.1/tests/team_delivery/test_qt_site_session_restore.py#L126-L175)和[保存账号登录](https://github.com/232577/workbox/blob/v1.0.0.20261205.1/tests/team_delivery/test_qt_site_saved_login.py#L164-L277)用例为对照。正式客户端必须分别验证：专用数据目录跨进程恢复会话，换数据目录或登出后不误用；只有用户已经明确保存账号时才走原生登录表单；手动输入优先；超时或失败回到手动入口，迟到结果不得提交或修改看板。

在用户现有 Windows 电脑的独立测试目录启动实际 C++ 应用，使用匿名站和独立数据。先保留一条已绑定项目和一条待同步本地记录，重启时让测试站暂时不可用；测试站恢复后新增一条本人任务。只点一次重试，验收原窗口正常显示、账号重验、新任务自动入看板且不重复、旧待同步记录保留，不需要再点同步。追加注销、切号和旧请求延迟回来的用例，旧清单不得覆盖新账号。单独检查重试栏只占一行。启动时清除开发 SDK 相关搜索路径，验证包内浏览器子进程、资源及语言文件，无实站或真账号参与此阶段。
