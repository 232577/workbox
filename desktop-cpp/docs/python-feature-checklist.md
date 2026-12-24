# WorkBox Python → C++ 功能验收清单

基准：Python 最新正式版 [v1.0.0.20261222.1](https://github.com/232577/workbox/releases/tag/v1.0.0.20261222.1)，标签解析后的源码提交为 `c4609427f0ec9668d44ffa27f3e22c2ea609f786`。原 **62 项**按 [12 月 5 日版](https://github.com/232577/workbox/releases/tag/v1.0.0.20261205.1)建立；12 月 11 日及 [12 月 17 日版](https://github.com/232577/workbox/releases/tag/v1.0.0.20261217.1)的增量保留。下列差异叠加到原对照项，不改变已有 C++ 证据的范围，也不代表各设备均已升级。

状态：**待验收**表示没有足够的 C++ 对等证据，不表示原版缺功能；**隔离**只覆盖表述的测试范围；**对等通过**必须有相同入口、成功与失败分支、数据回读和对应 Windows 证据。项目管理中的旧手工任务交接入口已退役，迁移保留历史记录，不恢复旧页面。正式切换前，还要验收真实授权环境及安装／升级／回退。

## 12 月 5 日至 11 日正式版增量

按[正式发布说明](https://github.com/232577/workbox/blob/v1.0.0.20261211.1/RELEASE_NOTES.md)核对。从 C++ 普通 Windows 入口使用匿名数据逐项验收，以下项目尚未标记为普通入口对等通过。

| 对照项 | 必验行为 |
| --- | --- |
| IN02 / IN03 | 有证据的列表序号、正式版已支持的 Word 手册与 ZIP 附注后缀可归入原项目。重拖不重复，原件字节不变；同名或证据不足时让用户选，取消不新建。 |
| PJ06a / WS05 | 拉取清单不触发开工；主动复制符合条件的待开发项目名才开工，只写同账号、同一已核验的原站任务并读回。查不到结果时不盲目重发。 |
| PJ02 / PJ13 | 滚动长列表后打开、切换并关闭详情，原列与滚动位置不跳回顶部，文件区无残留的上一项目内容。 |
| WS06 | 同账号同原站任务改名应更新原项目，保留材料和历史；同名不同任务 ID 不能合并。 |
| WS07a | 同事在网页完成而本地无交件时，项目移出待开发，重启后保留结果。混有无关的未知状态时不丢弃已确认项；不生成本机交付或网页写入。见 [#188](https://github.com/232577/workbox/pull/188)。 |

## 12 月 12 日至 17 日正式版增量

下列均为 C++ 普通入口仍需对等验收的扩展，不以已有隔离证据代替。

| 对照项 | 必验行为与 Python 证据 |
| --- | --- |
| IN02 / IN03 / IN05 | 优先完整登记名；V1.0 与 V2.0、有效的 (1)/(2) 轮次保留区别。微信重名后缀、已知材料后缀和前置编号只在有证据时作为比较别名；同账号已核实批次序号、历史/隐藏冲突和专用 ZIP 路由一起核对。取消不新建、不写入错项目。证据：`tests/test_manual_suffix_intake.py`、`tests/test_edition_suffix_intake.py`、`tests/test_observed_ordinals.py`。 |
| DL02 / DL05 / DL07 | 无材料项目允许明确人工确认完成，默认取消；不产生文件归档、交付事件、工作量、清理或网页写入。已登记材料缺失、确认期间出现新材料时禁止按空项目完成。证据：`tests/test_empty_project_delivery.py`。 |
| WS07a / PJ12 / PJ13 | 精确同账号、原站任务 ID 的网页已完成项目同时移出待开发、待交付；历史/全部视图、悬浮入口、导出、批次计数及重启读回保持一致。可信新状态回退才重新显示；不生成本机交付或网页写入。证据：`workbox/projects/original_site.py`、`tests/test_original_site_completion.py`、`tests/team_delivery/test_qt_site.py`。 |

## 12 月 22 日正式版（#195）新增验收

正式版精确 `c4609427f0ec9668d44ffa27f3e22c2ea609f786` 已于 12 月 23 日公开，安装器 SHA-256 `a1a543c13a9f83ff41392385108d8e28101edc2ce34bb528e69b39efc0b200b3`，[官方 Windows 安装验收](https://github.com/232577/workbox/actions/runs/51309771677)通过。以下验收不代表 C++ 对等通过，也不推定 Python 真实登录自启等未实测分支已验；每条仍须从 C++ 实际入口验证。

| 对照项 | 必验行为与 Python 证据 |
| --- | --- |
| SY01 / SY07 | Windows 登录自启默认关闭、明确开启后可按当前用户启动悬浮球且单实例；打开设置不产生配置外写，升级保留关闭选项、卸载只清自己启动项。实际注销/登录与重启验收，不用普通托盘测试代替。证据：`logon_startup.py`、`data_session.py`、`packaging/workbox.iss`、`test_logon_setting_isolated`、`test_data_session_entry`、`test_startup_snapshot_reuse`。 |
| WS01 | 内嵌网页 50–200% 缩放；真实 660×580 窄窗能点击匿名测试网页最右控件，1280 宽恢复 100%，不重载、不写网页或修改看板字体。证据：`test_narrow_original_window_zoom_reaches_clipped_control_without_reload`。 |
| IN02 / IN03 / IN04 / IN05 | 只在明确五种成对括号标注简称时允许省略整段简称进行比较；不猜裸简称、残缺括号或模糊命中。完整名冲突、历史/隐藏候选须进入人工选择，用户只能看到其有效目标；取消无写入。证据：`project_names.py`、`desktop_service.py`、`test_short_label_routing`。 |
| WS06 / WS08 / IN03 / IN04 / IN05 / IN07 | 同一原站任务的重做仅先通知；用户确认后创建新本地项目 ID 和独立工作区。旧历史、材料、统计不可被新轮次改写。文件、文件夹、重试及多项目 ZIP 统一在执行边界拒绝旧轮次、错账号、迟到绑定；取消不建新项目。证据：`site_rework`、`database._assert_intake_targets`、`folder_intake`、`bundle_analyzer`、`test_site_rework`、`test_rework_folder_boundary`。 |
| DL11 / FL04 | 归档后释放受管工作副本默认关闭。只处理新登记普通工作副本，具有完整归档和身份/内容核验，先预览确认再回收；编辑过、未知、ZIP、网络文件保留。恢复不覆盖较新或其他轮次材料，关闭策略仍可恢复。证据：`managed_copy_release.py`、`test_verified_copy_release`、`test_copy_release_preference`。 |
| PJ03 / PJ04 / PJ13 / SY01 | 长列只渲染视口并可到达全部行；同名按 ID 选中。筛选、导航、数据代次变化后旧菜单、拖放和 ZIP 响应不得作用于新目标；启动快照仅安全复用，同一份数据对比首屏响应。证据：`active_lane_geometry`、`test_active_lane_window`、`search_projection`、`project_query_generation`、`startup_snapshot_reuse`、`zip_result_scope`。 |

仍须独立验收上述功能，不因 NAS 联调或 Python 发布进度而跳过。

## 收件

| 编号 | 功能入口 | 对等验收 | 现用版对照 | C++ 状态 |
| --- | --- | --- | --- | --- |
| IN01 | 悬浮球拖入消息文本与粘贴 | 识别名称、备注及附注；空白、格式错误、中断不得建错项目 | tests/test_annotated_intake.py、tests/test_text_intake_reuse.py | 待验收 |
| IN02 | 重复消息、同名及别名处理 | 同一收件不重复建；匹配不唯一时要求核对 | tests/test_project_alias_matching.py、tests/test_text_intake_reuse.py | 待验收 |
| IN03 | 选文件或拖文件收件 | 保持源文件不变；确认副本内容、定位唯一项目 | workbox/desktop/desktop_controller.py、workbox/storage/file_matcher.py | 隔离：Windows C++ `cpp_anonymous_qt_word_drop` 原生匿名组件通过 Qt 拖放事件、人工选择/取消、后台复制、同字节去重、同名异内容拒绝、实体回执核验、双窗口并发与看板读回；四组收件/原数据库回归同时通过。仅单份本地 Word、匿名专用范围与合成 Qt 事件，并非 Explorer 鼠标或正式看板入口；普通入口、目录/ZIP、历史/重做、归档及原站写回尚待逐项对等验收。 |
| IN04 | 拖入文件夹并收件 | 有边界地复制目标文件，拒绝不支持或不安全目录；保护原件 | tests/test_folder_intake.py | 待验收 |
| IN05 | ZIP 收件、材料数和项目绑定 | 只读取可用元数据；多项目 ZIP 不擅自绑定，不解压执行 | workbox/storage/zip_content.py、workbox/storage/zip_manager.py | 待验收 |
| IN06 | 收件批次、回执和进度 | 历史批次关联不覆盖原批次；分别显示批次总项数和各状态 | tests/test_project_batch_flow.py、tests/test_batch_delivery_progress.py | 隔离：批次总数、回执和分组，不含完整收件 |
| IN07 | 收件记录、失败重试和取消 | 失败可解释；取消不误归档；恢复时同一材料不重复入库 | tests/test_intake_log_ui.py、tests/test_pending_intake_retry.py | 待验收 |
| IN08 | 收件时状态策略与既往交付标记 | 配置只影响适用项目，历史交付与当前开发状态不混为一谈 | tests/test_intake_status_policy.py、tests/test_prior_delivery_marker.py | 待验收 |

## 项目和看板

| 编号 | 功能入口 | 对等验收 | 现用版对照 | C++ 状态 |
| --- | --- | --- | --- | --- |
| PJ01 | 三列看板及列表切换 | 默认三列、四类状态不丢；切换保留项目和焦点 | tests/test_toolbox_project_board.py | 隔离：三列与列表 |
| PJ02 | 进入详情及单击切换 | 详细面板打开后单击别的项目即可切换，紧凑窗口同样验证 | tests/test_project_context_menu.py | 隔离：真实 Windows 窗口 |
| PJ03 | 多选、全选和键盘操作 | Ctrl、Shift、键盘导航、上下文操作符合现用版 | workbox/desktop/toolbox_board.py | 待验收 |
| PJ04 | 搜索及筛选 | 名称、批次、备注、材料；状态／类型／日期筛选可见且可清除 | tests/test_project_date_filter.py、tests/test_project_management_ui.py | 隔离：部分搜索与筛选 |
| PJ05 | 项目新增日期、截止日期和备注 | 日期边界、取消编辑、旧库缺字段可正确显示 | tests/test_project_added_dates.py、workbox/desktop/project_date_filter.py | 隔离：详情只读显示上海新增日期、原截止日期和纯文本备注摘要；验证跨日与未知日期。日期筛选和编辑待验收。 |
| PJ06 | 单项及批量改状态 | 只改选中项目；阻塞状态和有效历史不能被绕过 | tests/test_bulk_project_status_refresh.py | 隔离：内存副本状态修改 |
| PJ06a | 复制项目名后开工 | 只处理复制所选的待开发项目；本机成功不等于网页已确认，网页结果不明不重发 | tests/test_toolbox_project_board.py、tests/team_delivery/test_personal_desktop_flow.py（草稿 #180） | 隔离：看板复制、本地绑定及 Windows 本机 HTTP 模拟站独立读回已验，响应丢失或进程重启不重复发送，错账号或旧绑定不提交。产品浏览器和正式原站未接 |
| PJ07 | 紧急程度及批量加急 | 原站紧急级别与本地加急分别展现；批量操作不漏项 | tests/test_bulk_urgency.py | 隔离：颜色与可访问性 |
| PJ08 | 批次色标、合并回溯和未分批 | 同项目可有多次收件关联；批次总数不等于筛选后数量 | tests/test_project_batch_markers_ui.py、tests/test_project_batch_merge_history.py | 隔离：部分标签与分组；匿名账号切换时，同批次按账号计数，搜索不改变总数 |
| PJ09 | 项目归档、删除和恢复 | 隐藏或恢复记录不删除实体材料；选择批量目标需可核对 | tests/test_project_deletion.py、tests/test_bulk_project_delete.py | 隔离：归档、恢复副本 |
| PJ10 | 项目重命名、并入已有项目 | 先预览再确认；材料、名称别名、批次和有效交付历史保持关联 | tests/test_project_rename_merge_service.py、tests/test_project_merge_database.py、cpp_project_store_contract | 隔离：Windows 只读核对项目归属及记录；对直接存放的现行工作文件核对标识与字节、保持只读句柄，拒绝同名目标及异常版本关系。未核对归档材料字节，未接入确认界面、目标预留或合并写入 |
| PJ11 | 项目类型、默认类型及选择器 | 可新设默认；不能回填已有类型；统计按当前分类口径 | tests/test_default_project_type.py、tests/test_project_type_picker.py | 待验收 |
| PJ12 | 项目列表复制、待开发名单、批次及项目表导出 | 明确范围、筛选和选择；导出不修改项目 | tests/test_project_list_copy.py、tests/test_pending_project_export_ui.py、tests/test_project_batch_export.py、tests/test_project_table_export_ui.py | 隔离：已测切号后复制、日常待开发名单范围和明确选中编号校验；未接导出入口、批次或 XLSX 写入 |
| PJ13 | 交付后看板补位与滚动 | 仅目标移动，下方补位，上方、选择及滚动锚点不跳 | tests/test_project_refresh_performance_ui.py、workbox/desktop/completed_lane_geometry.py | 隔离：补位与选择 |
| PJ14 | 工作目录打开或迁移 | 只认登记路径；冲突、跨卷、失败恢复时保护文件 | tests/test_project_directory_changes.py、workbox/storage/project_directory_changes.py | 待验收 |

## 项目文件和材料核查

| 编号 | 功能入口 | 对等验收 | 现用版对照 | C++ 状态 |
| --- | --- | --- | --- | --- |
| FL01 | 当前项目文件列表 | 区分工作文件、ZIP、材料归档；识别真实存在和不可读，不读其他项目 | tests/test_project_documents.py、tests/test_project_documents_ui.py | 隔离：已登记元数据，不含目录扫描 |
| FL02 | 文件打开、复制、拖出和定位 | 只作用于选中文件，安全路径及错误恢复；不会误动源文件 | workbox/desktop/project_documents_ui.py、workbox/desktop/project_file_drag.py | 待验收 |
| FL03 | 文件拖到指定项目及交付选择 | 明示目标、来源和重名；切项目后不沿用旧选择 | workbox/desktop/project_file_drag.py、workbox/desktop/project_delivery_choice.py | 待验收 |
| FL04 | 文稿改版、历史查询及归档 | 新稿保留标准名称；旧稿留在已登记历史空间；异常可恢复 | tests/test_document_version_flow.py、tests/test_document_history_delivery.py | 待验收 |
| FL05 | 材料核查和清单导入 | 把缺项和待人工核查分开；逐项结果、可访问性和错误反馈 | tests/test_material_check_ui.py、tests/test_checklist_reader.py、tests/test_checklist_review.py、tests/test_checklist_accessibility.py | 待验收 |

## 本机交付及管理

| 编号 | 功能入口 | 对等验收 | 现用版对照 | C++ 状态 |
| --- | --- | --- | --- | --- |
| DL01 | 看板单项快捷交付 | 按卡片而非当前详情提交；重复点不重复；可继续点其他项目 | tests/test_toolbox_delivery_entry.py | 隔离：试验队列 |
| DL02 | 详情交付与批量交付 | 逐项目选择普通文件或 ZIP；空项、冲突、取消、部分失败继续。普通有效交付弹窗默认焦点在确认；主键盘 Enter／小键盘 Enter 各一次确认，展开版本列表时 Enter 只选版本，Esc 或焦点在取消时 Enter 不交付；待核对 ZIP 禁止确认，空材料确认仍默认取消。 | tests/test_bulk_project_delivery_ui.py、tests/test_bulk_project_delivery.py、tests/test_project_context_menu.py、tests/test_floating.py、tests/test_empty_project_delivery.py | 隔离：部分队列；实际弹窗键盘路径待验收 |
| DL03 | 本机归档及原件校验 | 归档可读字节验核，失败不显示已交付；文件锁和断电安全 | tests/test_delivery_archive.py、tests/test_delivery_archive_crash_retry.py | 隔离：普通文件、ZIP及重试 |
| DL04 | 交付回执、恢复和重复提交防护 | 待核对、失败、确认区分；重启、迟到回执和并发不重复 | tests/test_delivery_confirmation_lease.py、tests/test_delivery_serialization.py | 隔离：队列与回执 |
| DL05 | 交付记录、项目交付历史和日期 | 可按日期／今日等查看；记录与归档可定位；同名按项目识别 | tests/test_delivery_history.py、tests/test_delivery_home.py | 待验收 |
| DL06 | 撤销、更正和恢复有效性 | 记录追加而非覆写；旧轮次不冒认，状态和统计可复核 | tests/test_delivery_void_state.py、tests/test_delivery_management_ui.py | 待验收 |
| DL07 | 工作量纳入、排除和交付计数 | 工作量处理不撤销交付，同项目重交区别于首交 | tests/test_delivery_count_management.py、tests/test_delivery_type_stats.py | 待验收 |
| DL08 | 按交付类型、日期和批次统计 | 分组范围稳定；当前筛选与全批分开；未知归档数量不当作零 | tests/test_delivery_type_ui.py、tests/test_delivery_report_snapshot.py | 待验收 |
| DL09 | 交付表、工作量结果和归档记录导出 | 核查快照、作用范围、输出位置；不改业务数据或覆盖文件 | tests/test_delivery_export_ui.py、tests/test_export_publish_integrity.py | 待验收 |
| DL10 | 归档自动分类、精确和最少数量 | 关闭默认策略、显式启用；策略变更可撤销，老数据一致 | tests/test_archive_classification_exact.py、tests/test_archive_policy_ui.py | 待验收 |
| DL11 | 归档清理、读取保护及目录选择 | 实际文件删除须独立核实，保留有效交付与历史路径；失败不误报 | tests/test_delivery_cleanup_ui.py、tests/test_managed_archive.py | 待验收 |
| DL12 | 交付后联动配置及分目标重试 | 已配置目标分别记录结果；重试不重复本地归档或其它动作 | tests/test_delivery_linkage.py、workbox/desktop/delivery_linkage_settings.py | 待验收 |

## 原站网页联动及团队交件

| 编号 | 功能入口 | 对等验收 | 现用版对照 | C++ 状态 |
| --- | --- | --- | --- | --- |
| WS01 | 页内浏览、加载失败后重试 | 恢复只需一次重载，页面不被工具栏遮挡，不改本地项目 | tests/team_delivery/test_qt_site.py | 隔离：原生浏览器窗口恢复 |
| WS02 | 网页控件定位配置 | 兼容现有配置；缺失和无效区分；配置错误只停网页自动化 | tests/team_delivery/test_configuration.py、desktop-cpp/docs/zheshijia.md | 隔离：浏览器与配置 |
| WS03 | 登录、会话恢复、保存账号及切换 | 手动输入优先；会话失效、误登录、切账号时不带旧结果 | tests/team_delivery/test_qt_site_saved_login.py、tests/team_delivery/test_qt_site_session_restore.py | 隔离：本机站匿名账号 |
| WS04 | 网页读取本人项目 | 取待制作、进行中、预审退回，无漏页或串账号；失败不清空已有结果 | tests/team_delivery/test_personal_project_sync.py、tests/test_site_task_project_import.py | 隔离：本人项目读取 |
| WS05 | 导入看板、任务绑定及重放 | 账号＋任务号防同名串单；已建项目不重复；恢复登记失败 | tests/test_original_site_projects.py、tests/test_site_task_project_import.py | 隔离：同一 Windows 看板刷新、重复导入和账号变化，不含正式网页 |
| WS06 | 改派、同名冲突、解绑及任务改版 | 区分更名和新轮次；必须重新核对身份，不能自动绑错 | tests/test_original_site_projects.py、tests/team_delivery/test_account_pair.py | Windows 隔离数据库：原人原轮次的更名可更新；按真实项目 ID 和当前版本验证解绑、换绑预览，取消、冲突、已有原站交付记录时不放行。预览只读，正式改派、解绑仍未接入。 |
| WS07 | 首交后提交原站状态并回读 | 先成功归档再写同任务；超时先核对且不误报已完成 | tests/team_delivery/test_site_submission.py、tests/team_delivery/test_site_attempt_history.py | 隔离：Windows 看板交付、分阶段读回、防重复；持久回执绑定任务与交付事件，详情区分本机已交付与原站已确认，状态不明不重发。现用客户端及实站未接入。 |
| WS07a | 读取同事在原站已完成的项目 | 同账号、精确任务 ID；将已存在的待开发卡片显示为网页已完成，重启保持；不本机交付、不写站。未知状态行不影响已验证记录，错账号或弱匹配不移动 | [Python v1.0.0.20261211.1](https://github.com/232577/workbox/releases/tag/v1.0.0.20261211.1)、[#188](https://github.com/232577/workbox/pull/188)、cpp_project_store_contract、cpp_project_window_contract、cpp_optional_native_webengine_snapshot、cpp_optional_native_webengine_board_recovery | 隔离：本地测试网页读回完成后只保存到一次性数据库副本，同一窗口刷新后和独立进程重开均显示网页已完成；同一项目的较新预审退回会重回待开发，等时或错账号不会保存，不计本机交付；未接入正常会话、生产网页或正式安装 |
| WS08 | 已归档项目补同步原站 | 确认默认否并显示任务号；保留原件、首次交付时间和事件；旧材料不得补到新一轮 | tests/team_delivery/test_personal_desktop_flow.py、tests/test_original_site_projects.py | Windows 隔离验证：ZIP 经 C++ 确认、浏览器读回；普通文件通过已确认事件与逐件字节校验，拒绝改版、同大小改件和额外数据流。普通文件尚未接浏览器；均未接正式客户端或实站。 |
| WS09 | 办公室账号配对和团队交件 | 账号和项目配对校验；取消、错账号或资料不全不上传 | tests/team_delivery/test_account_pair.py、tests/team_delivery/test_pair_guard.py | Windows 匿名只读预览：核对双账号、会话、任务和版本；切换或登出须重新确认。未接 UI、上传或实站 |
| WS10 | 团队收件上传及原件回读 | 确认收件文件与原件一致后才回写原站；两处状态独立 | tests/team_delivery/test_office_handoff.py、tests/team_delivery/test_workbox_upload.py | Windows 隔离：逐字节核对 Word 并重查回执，另以本机模拟端点验证绑定任务、账号和版本后才提交；重启只回读、不重发。尚未接入正式桌面交付入口或任何实站。 |
| WS11 | 团队页面、接收与操作历史 | 区分待处理、已核对、失联；已处理任务可查，失败有单独恢复入口 | tests/team_delivery/test_office_panel.py、tests/test_team_delivery_workspace.py | 待验收 |

## 桌面设置、安装和恢复

| 编号 | 功能入口 | 对等验收 | 现用版对照 | C++ 状态 |
| --- | --- | --- | --- | --- |
| SY01 | 初次启动、目录选择和首次配置 | 首次与已有数据分开；取消不建空库、不覆盖现有目录 | tests/test_onboarding_startup.py、workbox/storage/first_run.py | 待验收 |
| SY02 | 悬浮入口、大小、拖动和位置记忆 | 重开及多屏仍可找回，独立拖放和上下文菜单 | tests/test_floating.py、workbox/desktop/floating_settings.py | 待验收 |
| SY03 | 系统托盘、后台及彻底退出 | 隐藏不杀队列，唤醒不多开，退出释放资源 | tests/test_window_lifecycle.py | 隔离：原生 Qt 托盘 |
| SY04 | 全局快捷键与冲突恢复 | 已占用提示；关闭和重开能正确登记／解绑 | tests/test_global_shortcut.py、tests/test_shutdown_shortcut_recovery.py | 待验收 |
| SY05 | 字体滑块、主题与对比度 | 连续 85–110% 并保留设置；字号变更可容纳更多信息，不乱布局 | tests/test_project_row_typography.py、tests/test_theme_accessibility.py | 隔离：原生字号；主题待验证 |
| SY06 | 滚动条、紧凑态、窗口尺寸与多屏 | 拖动稳定；滚动条统一；多屏切换与窗口恢复保持可用 | tests/test_compact_audit_regressions.py、tests/test_window_environment.py | 隔离 Windows 实窗：910×650 三栏等高、项目区增高 28 像素，保留字号与点击；多屏恢复未验 |
| SY07 | 安装选项和设置的开机自启 | 安装器和设置相应；改动后重启验证，不覆盖他人启动项 | tests/test_onboarding_startup.py、desktop-cpp/tests/startup_preference_test.cpp | 隔离：设置与托盘，未改实际开机项 |
| SY08 | 通知、反馈和失败提示 | 区分短暂成功与要处理的错误，具体原因可定位 | workbox/desktop/desktop_controller.py、tests/test_intake_log_ui.py | 待验收 |
| SY09 | 检查更新、下载安装及重开 | 读取正式渠道、失败以前版可用，完整包和支持的增量各自验收 | tests/test_online_update_ui.py、tests/test_incremental_update.py | 待验收 |
| SY10 | 旧库、设置、工作区、归档和历史兼容 | 校验已知结构；账号会话不跨身份；升级与回退保留工作文件 | tests/test_update_helper.py、tests/test_snapshot_manager.py、docs/UPDATE-RECOVERY.md | 待验收 |
| SY11 | 备份、快照和重启后的失败恢复 | 快照可读回、原件受保护；不把未完成状态冒记为成功 | tests/test_snapshot_manager.py、tests/test_primary_refresh_recovery.py | 待验收 |
| SY12 | 正式包、依赖检测及用户电脑验收 | 核对包来源与校验值；干净环境和已装环境分别验证，不提前换正式版 | tests/test_update_release_gate.py、docs/RELEASING.md | 待验收 |

## 开发顺序

1. 先做 WS04–WS08 的本机隔离闭环，把网页读取、同窗口导入、首次回写和事后补同步分别交验；接着联测 WS09–WS11。
2. 逐步补齐 IN、PJ、FL、DL 的本机功能，先锁定数据和失败恢复，再优化操作。SY 的安装、自启和数据回退作为正式切换门槛，不用原型启动代替。
3. 每个变更把功能编号写进提交或测试记录，记录确切提交、验证场景及遗留项。没有证据的条目保留待验收，不删除、不合并掩盖。有新功能先登记。第 1 步优先，不意味着其它条目可跳过。

## 第三方库选用

| 子系统 | 候选及采用原则 | 进入正式包之前 |
| --- | --- | --- |
| 桌面和大型列表 | 继续用已在 C++ 窗口实测的 Qt Widgets 与 [Qt 模型接口](https://doc.qt.io/qt-6/qabstractitemmodel.html)；Qt Quick 只有在同负载实测有明显收益时才替换 | 同一份至少 876 项数据，比较首屏、滚动、字号拖动、键盘和读屏 |
| 浏览器 | 用已通过匿名测试的 [Qt WebEngine 配置和会话](https://doc.qt.io/qt-6/qwebengineprofile.html)；优先复用受支持接口，网页定位走受约束配置，不硬编码窗口坐标 | 同源、登录恢复、更新依赖体积、无网络/错账号回退、任务级提交回读 |
| SQLite 兼容和未来内网并发 | 现用 SQLite 格式必须可迁移，本地可离线；多人同时写走经认证的服务，PostgreSQL 可与其它服务端候选对比，不把 SQLite 数据文件放共享盘直接并写（[SQLite 网络使用说明](https://www.sqlite.org/useovernet.html)） | 事务、冲突、幂等、离线队列及备份恢复；未验收不动正式数据 |
| 文件、ZIP 和日志 | 优先 STL、Qt 文件能力与 [libarchive](https://libarchive.org/) 的只读 ZIP，诊断优先 [spdlog 异步日志](https://github.com/gabime/spdlog/wiki/Asynchronous-logging) 并保留已审版本；不重复自写成熟能力 | 文件边界、错包、中文路径、失败不覆盖，同一负载比较内存、启动和响应；日志不记录凭据或充当业务回执 |

库的选择与功能验收分开：确认许可证、固定可复现的版本、支持 Windows x64 构建和回退，并用相同任务与旧实现对照。不为换库重写已经达标的功能。
