# PJ12 选中项目表：隔离原生 XLSX 试验

当前只覆盖 **明确选中的 1–500 个、未归档、无合并或历史重做关系、原站当前直接绑定项目**。实际普通项目清单使用已验证的账号、登录代数及任务集合冻结编号；再次读取时仍须同一账号和集合，业务源不写。界面复用 Qt Widgets 表格、标准保存对话框，取消或换号立即失效。正式身份下只读预览，此候选没有正式导出到任意用户路径的授权。匿名 `cpp-project-export-fixture-*/fixture.sqlite` 且账号 `fixture-export-a` 才提供已有专用 `exports` 子目录的新 XLSX 保存。原文件不替换；不支持确认覆盖、网络路径、第二工作区或其他业务目录。

本试验不是全部 PJ12：待开发全量、筛选导出、归档/重做/合并、交付总计、后台进度及处理中途取消、正式任意目标文件保护仍待实现或验收。独立开发测试不表示正式版本安装或 Windows 验收通过。

## 锁定成熟依赖与许可证

- Libxlsxwriter 1.2.3 官方 tag `v1.2.3`，commit `051a01a2c31eb55fa467964a2c2328cfb8bcbde8`：https://github.com/jmcnamara/libxlsxwriter/tree/v1.2.3
  - 原始归档 https://codeload.github.com/jmcnamara/libxlsxwriter/tar.gz/refs/tags/v1.2.3
  - SHA256 `63f070c19c97ce4d5dfcbc1fa8cc5237d4c9decf39341a31188dbdceef93b542`
  - Git `include/xlsxwriter.h` blob `fb41018b797e5c648fbfa4dac06899a4542fb6e5`；`include/xlsxwriter/workbook.h` blob `f10f1f5e30a31e8485092aa556f0830924b24006`；`CMakeLists.txt` blob `c9ceb6c308423002dfd7fe78d27fdb1d7ab3f51a`；`License.txt` blob `2ae6722568fe99ab8bd6629ffd393c886c8ba744`。
  - 完整原始许可证连同上游附带组件许可证在 `../third_party/libxlsxwriter-1.2.3-LICENSE.txt`；分发试验程序必须随附，不能去除上游版权或许可证。
- Zlib 1.3.1 复用现有 CPP ZIP CI 锁： https://github.com/madler/zlib/archive/v1.3.1.tar.gz
  - SHA512 `8c9642495bafd6fad4ab9fb67f09b268c69ff9af0f4f20cf15dfc18852ff1f312bd8ca41de761b3f8d8e90e77d79f2ccacd3d4c5b19e475ecf09d021fdfe9088`
  - 原始许可证 `../third_party/zlib-1.3.1-LICENSE.txt`。不得替换为未知版本或隐式联网构建。

试验构建外部先核验归档、解压安全及许可证副本；在独立 MSVC x64 Release SDK 构建 Zlib 1.3.1 和上游 Libxlsxwriter 1.2.3 静态库（`BUILD_SHARED_LIBS=OFF`，MSVC 运行库与程序一致，使用已核验 zlib include/library；不启用可选系统 minizip/OpenSSL/额外无关功能），再显式传入其绝对 include/library 路径、已锁 zlib 与 Qt 6.8.3 实际 SDK。此选项默认 OFF，不允许与 startup/WebEngine/ZIP 等专用试验组合，无自动下载或普通 CI 改动。真正的 MSVC 编译/ABI 与 Qt 测试尚须独立 Windows runner 验证。

```
cmake -S desktop-cpp -B <isolated-build> -DWORKBOX_CPP_XLSX_EXPORT_TRIAL=ON -DWORKBOX_CPP_XLSXWRITER_INCLUDE=<verified-sdk/include> -DWORKBOX_CPP_XLSXWRITER_LIBRARY=<verified-static-library> -DZLIB_INCLUDE_DIR=<verified-zlib/include> -DZLIB_LIBRARY=<verified-zlib-static-library> -DCMAKE_PREFIX_PATH=<verified-Qt-6.8.3> -DBUILD_TESTING=ON
cmake --build <isolated-build> --config Release --target project_table_export_test project_table_export_window_test
ctest --test-dir <isolated-build> -C Release -R '^cpp_selected_project_xlsx_(window_)?trial$' --no-tests=error -V
```

独立验收 Python 只使用 openpyxl 读取真实 C++ 生成的文件（不参与生成），需已核验的 Python/openpyxl。校验两个中文工作表、顺序和长编号原文、公式样貌文本原文、时区、批次、源数据库字节、已有目标和硬链接不能覆盖。Windows Qt 试验还驱动原普通控件的取消/换号/重新选择/真实另存。Linux 原生闭环可以在独立 GCC/zlib/Libxlsxwriter 构建环境验证，不能代替 Windows NTFS 及 Qt 结果。
