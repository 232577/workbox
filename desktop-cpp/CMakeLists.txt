cmake_minimum_required(VERSION 3.24)
project(WorkBoxCppPrototype LANGUAGES CXX)

option(WORKBOX_CPP_BUILD_GUI "Build the Qt Widgets prototype" ON)
# Explicit opt-in only; ordinary target and packaging remain native by default.
option(WORKBOX_CPP_FLUENT_STYLE "Use verified offline FluentQt source in the ordinary WorkBoxCppPrototype" OFF)
# Separate reversible collections slice; do not silently change the first ten controls.
option(WORKBOX_CPP_FLUENT_DATAGRID "Use upstream DataGrid in the ordinary project list" OFF)
if(WORKBOX_CPP_FLUENT_DATAGRID AND NOT WORKBOX_CPP_FLUENT_STYLE)
    message(FATAL_ERROR "Fluent DataGrid requires the verified Fluent product style")
endif()
set(WORKBOX_CPP_FLUENT_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/third_party/FluentQt" CACHE PATH
    "Location of the exact, separately provisioned 391-file FluentQt source kit")
option(WORKBOX_CPP_STARTUP_PERF_FIXTURE "Build the isolated anonymous startup instrumentation executable" OFF)
if(WORKBOX_CPP_FLUENT_STYLE AND (NOT WORKBOX_CPP_BUILD_GUI OR WORKBOX_CPP_STARTUP_PERF_FIXTURE))
    message(FATAL_ERROR "Fluent product style requires ordinary GUI and cannot mix with the isolated startup performance fixture")
endif()
# Historical SDK comparison only; default build and installer remain unchanged.
option(WORKBOX_CPP_ZIP_METADATA_CHECKER "Build the isolated native ZIP metadata comparison" OFF)
set(WORKBOX_CPP_ZIP_QA_NTFS_ROOT "" CACHE PATH "Verified private NTFS working directory for ZIP fixture tests")
set(WORKBOX_CPP_ZIP_QA_SDK_BIN "" CACHE PATH "Verified pinned x64 Windows SDK release DLL directory")
option(WORKBOX_CPP_LIBARCHIVE_PROBE "Build an isolated read-only ZIP dependency probe" OFF)
option(WORKBOX_CPP_WEBENGINE_PROBE "Build the isolated offline native WebEngine probe" OFF)
option(WORKBOX_CPP_XLSX_EXPORT_TRIAL "Enable isolated selected-project XLSX trial; no production publishing" OFF)
option(WORKBOX_CPP_MATERIAL_CHECK_TRIAL "Enable isolated read-only current materials check" OFF)
set(WORKBOX_CPP_XLSXWRITER_INCLUDE "" CACHE PATH "Verified libxlsxwriter 1.2.3 include directory")
set(WORKBOX_CPP_XLSXWRITER_LIBRARY "" CACHE FILEPATH "Verified static libxlsxwriter 1.2.3 library")
set(WORKBOX_CPP_PROFILE_INCLUDE "" CACHE PATH "Directory containing the verified nlohmann/json.hpp for the opt-in local configuration probe")
set(WORKBOX_CPP_SPDLOG_INCLUDE "" CACHE PATH "Verified spdlog 1.17.0 headers for the opt-in logging trial")
option(WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA "Independent registered Windows anonymous read-only owner QA (never an ordinary install path)" OFF)
set(WORKBOX_CPP_REGISTERED_WIN_QA_ROOT "" CACHE PATH "An explicit fresh isolated runner NTFS root with approved QA basename, provisioned only by the Windows contract")
include(CTest)
if(WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA)
    if(NOT WIN32 OR NOT MSVC OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8 OR NOT WORKBOX_CPP_BUILD_GUI OR NOT BUILD_TESTING OR
       WORKBOX_CPP_FLUENT_STYLE OR WORKBOX_CPP_FLUENT_DATAGRID OR WORKBOX_CPP_FLUENT_QA OR
       WORKBOX_CPP_STARTUP_PERF_FIXTURE OR WORKBOX_CPP_ZIP_METADATA_CHECKER OR WORKBOX_CPP_LIBARCHIVE_PROBE OR
       WORKBOX_CPP_WEBENGINE_PROBE OR WORKBOX_CPP_XLSX_EXPORT_TRIAL OR WORKBOX_CPP_MATERIAL_CHECK_TRIAL OR
       WORKBOX_CPP_PROFILE_INCLUDE OR WORKBOX_CPP_SPDLOG_INCLUDE)
        message(FATAL_ERROR "Registered Windows anonymous owner requires an isolated x64 MSVC Qt QA build, default-off and no other trials")
    endif()
    if(NOT IS_ABSOLUTE "${WORKBOX_CPP_REGISTERED_WIN_QA_ROOT}")
        message(FATAL_ERROR "Provide the explicit isolated runner QA root; no production path or fallback")
    endif()
    file(TO_CMAKE_PATH "${WORKBOX_CPP_REGISTERED_WIN_QA_ROOT}" WORKBOX_CPP_REGISTERED_WIN_ROOT_CMAKE)
    get_filename_component(_wb_qa_name "${WORKBOX_CPP_REGISTERED_WIN_ROOT_CMAKE}" NAME)
    string(LENGTH "${_wb_qa_name}" _wb_qa_length)
    if(NOT _wb_qa_length EQUAL 51 OR NOT _wb_qa_name MATCHES "^wb-native-owner-qa-[0-9a-f]+$" OR
       NOT WORKBOX_CPP_REGISTERED_WIN_ROOT_CMAKE MATCHES "^[A-Za-z]:/[A-Za-z0-9_./ -]+$")
        message(FATAL_ERROR "Registered Windows QA root requires a fixed canonical drive path and unique QA basename")
    endif()
    configure_file(src/registered_workspace_win_config.hpp.in
        "${CMAKE_CURRENT_BINARY_DIR}/registered_workspace_win_config.hpp" @ONLY)
endif()

if(WORKBOX_CPP_SPDLOG_INCLUDE)
    find_package(Qt6 6.8 REQUIRED COMPONENTS Core)
    add_executable(diagnostic_log_trial experiments/diagnostic_log_trial.cpp)
    target_compile_features(diagnostic_log_trial PRIVATE cxx_std_20)
    target_include_directories(diagnostic_log_trial SYSTEM PRIVATE "${WORKBOX_CPP_SPDLOG_INCLUDE}")
    target_link_libraries(diagnostic_log_trial PRIVATE Qt6::Core)
    if(MSVC)
        target_compile_options(diagnostic_log_trial PRIVATE /utf-8 /W4)
        target_compile_definitions(diagnostic_log_trial PRIVATE SPDLOG_WCHAR_FILENAMES)
    endif()
    if(BUILD_TESTING)
        add_test(NAME cpp_optional_diagnostic_logging COMMAND diagnostic_log_trial)
        set_tests_properties(cpp_optional_diagnostic_logging PROPERTIES TIMEOUT 20)
    endif()
endif()

if(WORKBOX_CPP_PROFILE_INCLUDE)
    file(SHA256 "${WORKBOX_CPP_PROFILE_INCLUDE}/nlohmann/json.hpp" profile_header_sha)
    if(NOT profile_header_sha STREQUAL "aaf127c04cb31c406e5b04a63f1ae89369fccde6d8fa7cdda1ed4f32dfc5de63")
        message(FATAL_ERROR "The configured original-site profile header differs from the verified nlohmann/json 3.12.0 header")
    endif()
    add_library(workbox_original_site_profile STATIC src/original_site_profile.cpp)
    target_include_directories(workbox_original_site_profile PUBLIC src PRIVATE "${WORKBOX_CPP_PROFILE_INCLUDE}")
    target_compile_features(workbox_original_site_profile PUBLIC cxx_std_20)
    add_executable(original_site_profile_probe experiments/original_site_profile_probe.cpp)
    target_include_directories(original_site_profile_probe PRIVATE "${WORKBOX_CPP_PROFILE_INCLUDE}")
    target_link_libraries(original_site_profile_probe PRIVATE workbox_original_site_profile)
    if(MSVC)
        target_compile_options(workbox_original_site_profile PRIVATE /utf-8 /W4 /WX)
        target_compile_options(original_site_profile_probe PRIVATE /utf-8 /W4 /WX)
    endif()
endif()

if(WORKBOX_CPP_WEBENGINE_PROBE)
    if(NOT TARGET workbox_original_site_profile)
        message(FATAL_ERROR "The offline WebEngine probe requires the verified profile include directory")
    endif()
    find_package(Qt6 6.8.3 EXACT REQUIRED COMPONENTS Widgets WebEngineCore)
    add_executable(native_webengine_probe experiments/native_webengine_probe.cpp)
    target_link_libraries(native_webengine_probe PRIVATE workbox_original_site_profile Qt6::Widgets Qt6::WebEngineCore)
    add_executable(native_webengine_loopback experiments/native_webengine_loopback.cpp src/original_site_snapshot.cpp)
    target_include_directories(native_webengine_loopback PRIVATE src)
    target_link_libraries(native_webengine_loopback PRIVATE workbox_original_site_profile Qt6::Widgets Qt6::WebEngineCore)
    add_executable(native_webengine_login_trial experiments/native_webengine_login_trial.cpp)
    target_compile_features(native_webengine_login_trial PRIVATE cxx_std_20)
    target_link_libraries(native_webengine_login_trial PRIVATE Qt6::Widgets Qt6::WebEngineCore)
    if(MSVC)
        target_compile_options(native_webengine_probe PRIVATE /utf-8 /W4 /WX)
        target_compile_options(native_webengine_loopback PRIVATE /utf-8 /W4 /WX)
        target_compile_options(native_webengine_login_trial PRIVATE /utf-8 /W4 /WX)
    endif()
endif()

if(WORKBOX_CPP_LIBARCHIVE_PROBE)
    find_package(LibArchive 3.7.4 REQUIRED)
    add_executable(workbox_libarchive_probe experiments/libarchive_zip_probe_main.cpp)
    target_compile_features(workbox_libarchive_probe PRIVATE cxx_std_20)
    target_link_libraries(workbox_libarchive_probe PRIVATE LibArchive::LibArchive)
    if(MSVC)
        target_compile_options(workbox_libarchive_probe PRIVATE /utf-8)
    endif()
endif()

if(WORKBOX_CPP_ZIP_METADATA_CHECKER)
    if(NOT WIN32 OR NOT MSVC OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
        message(FATAL_ERROR "Historical ZIP QA candidate requires Windows MSVC x64")
    endif()
    find_package(LibArchive 3.7.4 EXACT REQUIRED)
    find_package(ZLIB 1.3.1 EXACT REQUIRED)
    add_library(workbox_zip_metadata_checker STATIC src/zip_metadata_checker.cpp)
    target_include_directories(workbox_zip_metadata_checker PUBLIC src)
    target_compile_features(workbox_zip_metadata_checker PRIVATE cxx_std_20)
    target_compile_options(workbox_zip_metadata_checker PRIVATE /utf-8)
    target_link_libraries(workbox_zip_metadata_checker PRIVATE LibArchive::LibArchive bcrypt)
endif()

add_library(workbox_project_store src/project_store.cpp src/delivery_history.cpp src/zip_source_integrity.cpp src/durable_ordinary_intake.cpp)
target_include_directories(workbox_project_store PUBLIC src)
target_compile_features(workbox_project_store PUBLIC cxx_std_20)
if(WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA)
    target_compile_definitions(workbox_project_store PUBLIC WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA=1)
endif()
if(MSVC)
    target_compile_options(workbox_project_store PUBLIC /utf-8)
endif()
if(WIN32)
    target_link_libraries(workbox_project_store PRIVATE winsqlite3 bcrypt)
else()
    find_package(SQLite3 REQUIRED)
    target_link_libraries(workbox_project_store PRIVATE SQLite::SQLite3)
endif()

if(WORKBOX_CPP_MATERIAL_CHECK_TRIAL)
    if(NOT WORKBOX_CPP_BUILD_GUI OR WORKBOX_CPP_STARTUP_PERF_FIXTURE OR WORKBOX_CPP_XLSX_EXPORT_TRIAL OR
       WORKBOX_CPP_WEBENGINE_PROBE OR WORKBOX_CPP_LIBARCHIVE_PROBE OR WORKBOX_CPP_ZIP_METADATA_CHECKER)
        message(FATAL_ERROR "Run material check independently of other trials, with Qt Widgets")
    endif()
    target_sources(workbox_project_store PRIVATE src/material_check_data.cpp)
    target_compile_definitions(workbox_project_store PUBLIC WORKBOX_CPP_MATERIAL_CHECK_TRIAL)
endif()

if(WORKBOX_CPP_XLSX_EXPORT_TRIAL)
    if(WORKBOX_CPP_STARTUP_PERF_FIXTURE OR WORKBOX_CPP_WEBENGINE_PROBE OR WORKBOX_CPP_LIBARCHIVE_PROBE OR
       WORKBOX_CPP_ZIP_METADATA_CHECKER OR WORKBOX_CPP_PROFILE_INCLUDE OR WORKBOX_CPP_SPDLOG_INCLUDE)
        message(FATAL_ERROR "Run selected-project XLSX independently of other trial gates")
    endif()
    if(NOT IS_ABSOLUTE "${WORKBOX_CPP_XLSXWRITER_INCLUDE}" OR
       NOT EXISTS "${WORKBOX_CPP_XLSXWRITER_INCLUDE}/xlsxwriter.h" OR
       NOT IS_ABSOLUTE "${WORKBOX_CPP_XLSXWRITER_LIBRARY}" OR NOT EXISTS "${WORKBOX_CPP_XLSXWRITER_LIBRARY}")
        message(FATAL_ERROR "Provide the externally verified pinned libxlsxwriter 1.2.3 static SDK; never fetch silently")
    endif()
    find_package(ZLIB 1.3.1 EXACT REQUIRED)
    target_sources(workbox_project_store PRIVATE src/project_table_export.cpp src/project_table_xlsx_trial.cpp)
    target_compile_definitions(workbox_project_store PUBLIC WORKBOX_CPP_XLSX_EXPORT_TRIAL)
    target_include_directories(workbox_project_store PRIVATE "${WORKBOX_CPP_XLSXWRITER_INCLUDE}")
    target_link_libraries(workbox_project_store PRIVATE "${WORKBOX_CPP_XLSXWRITER_LIBRARY}" ZLIB::ZLIB)
endif()

if(WORKBOX_CPP_BUILD_GUI)
    find_package(Qt6 6.8 REQUIRED COMPONENTS Core Widgets)
    if(WORKBOX_CPP_XLSX_EXPORT_TRIAL)
        find_package(Qt6 6.8.3 EXACT REQUIRED COMPONENTS Core Widgets)
    endif()
    find_package(Threads REQUIRED)
    add_library(workbox_original_site_snapshot STATIC src/original_site_snapshot.cpp)
    target_include_directories(workbox_original_site_snapshot PUBLIC src)
    target_compile_features(workbox_original_site_snapshot PUBLIC cxx_std_20)
    target_link_libraries(workbox_original_site_snapshot PUBLIC Qt6::Core)
    if(MSVC)
        target_compile_options(workbox_original_site_snapshot PUBLIC /utf-8)
    endif()

    if(WORKBOX_CPP_FLUENT_STYLE)
        find_package(Qt6 6.8.3 EXACT REQUIRED COMPONENTS Core Widgets)
        include(cmake/VerifyFluentQtSource.cmake)
        workbox_verify_fluent_source("${WORKBOX_CPP_FLUENT_SOURCE_DIR}")
        foreach(flag BUILD_TESTS BUILD_GALLERY BUILD_SPATIAL BUILD_EXAMPLES BUILD_PYSIDE6_BINDINGS
                     BUILD_WEBASSEMBLY_SUPPORT INSTALL ENABLE_GALLERY_PACKAGING ENABLE_SANITIZERS)
            set(FLUENT_QT_${flag} OFF)
        endforeach()
        add_subdirectory("${WORKBOX_CPP_FLUENT_SOURCE_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/fluent-verified" EXCLUDE_FROM_ALL)
        add_library(workbox_fluent_appearance STATIC src/fluent_workspace_bootstrap.cpp)
        target_include_directories(workbox_fluent_appearance PUBLIC src)
        target_compile_features(workbox_fluent_appearance PUBLIC cxx_std_20)
        target_compile_definitions(workbox_fluent_appearance INTERFACE WORKBOX_CPP_USE_FLUENT_STYLE=1)
        if(WORKBOX_CPP_FLUENT_DATAGRID)
            target_compile_definitions(workbox_fluent_appearance INTERFACE WORKBOX_CPP_USE_FLUENT_DATAGRID=1)
        endif()
        target_link_libraries(workbox_fluent_appearance PUBLIC FluentQt::FluentQt Qt6::Widgets)
        if(MSVC)
            target_compile_options(workbox_fluent_appearance PRIVATE /utf-8)
        endif()
        set(_workbox_cjk_dir "${WORKBOX_CPP_FLUENT_SOURCE_DIR}/third_party/fonts/noto-sans-sc")
        qt_add_resources(workbox_fluent_appearance workbox_fluent_font
            PREFIX "/workbox/fluent/fonts" BASE "${_workbox_cjk_dir}"
            FILES "${_workbox_cjk_dir}/NotoSansSC-Regular.otf")
    endif()

    if(WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA)
        find_package(Qt6 6.8.3 EXACT REQUIRED COMPONENTS Core Widgets)
        add_library(workbox_registered_workspace_win STATIC src/registered_workspace_win.cpp src/registered_workspace_manifest.cpp)
        target_include_directories(workbox_registered_workspace_win PUBLIC src PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
        target_link_libraries(workbox_registered_workspace_win PUBLIC workbox_project_store Qt6::Widgets PRIVATE advapi32)
        target_compile_options(workbox_registered_workspace_win PRIVATE /utf-8)
    endif()
    add_library(workbox_prototype_window STATIC src/prototype_window.cpp src/delivery_history_dialog.cpp src/delivery_queue.cpp src/tray_session.cpp
        src/startup_preference.cpp src/startup_settings_row.cpp)
    target_link_libraries(workbox_prototype_window PUBLIC workbox_project_store workbox_original_site_snapshot Qt6::Widgets PRIVATE Threads::Threads)
    if(WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA)
        target_link_libraries(workbox_prototype_window PUBLIC workbox_registered_workspace_win)
    endif()
    if(WORKBOX_CPP_FLUENT_STYLE)
        target_link_libraries(workbox_prototype_window PUBLIC workbox_fluent_appearance)
    endif()
    if(WORKBOX_CPP_MATERIAL_CHECK_TRIAL)
        target_sources(workbox_prototype_window PRIVATE src/material_check_trial.cpp src/material_check_dialog.cpp)
    endif()
    if(WORKBOX_CPP_XLSX_EXPORT_TRIAL)
        target_sources(workbox_prototype_window PRIVATE src/project_table_export_dialog.cpp)
    endif()
    qt_add_executable(WorkBoxCppPrototype src/main.cpp)
    target_link_libraries(WorkBoxCppPrototype PRIVATE workbox_prototype_window)
    set_target_properties(WorkBoxCppPrototype PROPERTIES WIN32_EXECUTABLE TRUE)
    if(WORKBOX_CPP_FLUENT_STYLE)
        # Materialize the actual notices next to the ordinary candidate
        # executable. A later packaging gate must include this directory.
        set(_workbox_notices
            LICENSE THIRD_PARTY_NOTICES.md TRADEMARKS.md
            third_party/fonts/inter/LICENSE.txt third_party/fonts/inter/README.md
            third_party/fonts/noto-sans-sc/LICENSE.txt third_party/fonts/noto-sans-sc/README.md
            third_party/icons/fluentui-system-icons/LICENSE.txt third_party/icons/fluentui-system-icons/NOTICE.txt
            third_party/icons/fluentui-system-icons/README.md)
        foreach(notice IN LISTS _workbox_notices)
            get_filename_component(notice_dir "${notice}" DIRECTORY)
            add_custom_command(TARGET WorkBoxCppPrototype POST_BUILD
                COMMAND "${CMAKE_COMMAND}" -E make_directory
                    "$<TARGET_FILE_DIR:WorkBoxCppPrototype>/third-party-notices/FluentQt/${notice_dir}"
                COMMAND "${CMAKE_COMMAND}" -E copy_if_different
                    "${WORKBOX_CPP_FLUENT_SOURCE_DIR}/${notice}"
                    "$<TARGET_FILE_DIR:WorkBoxCppPrototype>/third-party-notices/FluentQt/${notice}"
                VERBATIM)
        endforeach()
    endif()
    if(WORKBOX_CPP_WEBENGINE_PROBE)
        target_sources(WorkBoxCppPrototype PRIVATE src/native_board_fixture.cpp)
        target_compile_definitions(WorkBoxCppPrototype PRIVATE WORKBOX_CPP_NATIVE_BOARD_FIXTURE=1)
        target_link_libraries(WorkBoxCppPrototype PRIVATE Qt6::WebEngineCore)
        find_package(Qt6 6.8.3 EXACT REQUIRED COMPONENTS Test)
        add_executable(native_webengine_board_trial experiments/native_webengine_board_trial.cpp)
        target_link_libraries(native_webengine_board_trial PRIVATE workbox_prototype_window workbox_original_site_snapshot Qt6::Test)
        add_dependencies(native_webengine_board_trial native_webengine_loopback)
        if(MSVC)
            target_compile_options(native_webengine_board_trial PRIVATE /utf-8 /W4 /WX)
        endif()
    endif()
endif()

if(WORKBOX_CPP_STARTUP_PERF_FIXTURE)
    if(NOT WIN32 OR NOT MSVC OR NOT CMAKE_SIZEOF_VOID_P EQUAL 8 OR NOT WORKBOX_CPP_BUILD_GUI OR
       WORKBOX_CPP_WEBENGINE_PROBE OR WORKBOX_CPP_LIBARCHIVE_PROBE OR WORKBOX_CPP_ZIP_METADATA_CHECKER OR
       WORKBOX_CPP_PROFILE_INCLUDE OR WORKBOX_CPP_SPDLOG_INCLUDE)
        message(FATAL_ERROR "Startup performance fixture requires isolated Windows MSVC x64 Qt Widgets, no other trials")
    endif()
    find_package(Qt6 6.8.3 EXACT REQUIRED COMPONENTS Widgets Test)
    # Compile the same prototype/store sources into an explicitly opted-in
    # executable. No macro or new linked object on the ordinary app/library.
    add_executable(workbox_startup_perf_fixture tests/startup_perf_fixture_main.cpp
        src/prototype_window.cpp src/delivery_history_dialog.cpp src/project_store.cpp src/delivery_history.cpp src/zip_source_integrity.cpp
        src/durable_ordinary_intake.cpp src/delivery_queue.cpp src/tray_session.cpp
        src/startup_preference.cpp src/startup_settings_row.cpp)
    target_include_directories(workbox_startup_perf_fixture PRIVATE src)
    target_compile_features(workbox_startup_perf_fixture PRIVATE cxx_std_20)
    target_compile_definitions(workbox_startup_perf_fixture PRIVATE WORKBOX_CPP_STARTUP_PERF_FIXTURE)
    target_compile_options(workbox_startup_perf_fixture PRIVATE /utf-8)
    target_link_libraries(workbox_startup_perf_fixture PRIVATE workbox_original_site_snapshot
        Qt6::Widgets Qt6::Test Threads::Threads winsqlite3 bcrypt psapi)
endif()

if(BUILD_TESTING)
    find_package(Python3 3.11 REQUIRED COMPONENTS Interpreter)
    add_test(NAME cpp_project_listing_sparse_totals_contract
        COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/project_listing_sparse_totals_test.py")
    set_tests_properties(cpp_project_listing_sparse_totals_contract PROPERTIES TIMEOUT 30)
    add_executable(project_board_projection_test tests/project_board_projection_test.cpp)
    target_include_directories(project_board_projection_test PRIVATE src)
    target_compile_features(project_board_projection_test PRIVATE cxx_std_20)
    if(MSVC)
        target_compile_options(project_board_projection_test PRIVATE /utf-8)
    endif()
    add_test(NAME cpp_project_board_projection_contract COMMAND project_board_projection_test)
    set_tests_properties(cpp_project_board_projection_contract PROPERTIES TIMEOUT 30)
    if(TARGET workbox_startup_perf_fixture)
        # Pure parser/schema-fixture tests only. Native run is a separate,
        # explicit reviewed command, never part of the ordinary CTest gate.
        add_test(NAME cpp_startup_perf_contract COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/startup_perf_contract_test.py")
        set_tests_properties(cpp_startup_perf_contract PROPERTIES TIMEOUT 120)
    endif()
    if(WORKBOX_CPP_ZIP_METADATA_CHECKER)
        if(NOT IS_ABSOLUTE "${WORKBOX_CPP_ZIP_QA_NTFS_ROOT}" OR NOT IS_DIRECTORY "${WORKBOX_CPP_ZIP_QA_NTFS_ROOT}" OR
           NOT IS_ABSOLUTE "${WORKBOX_CPP_ZIP_QA_SDK_BIN}" OR NOT IS_DIRECTORY "${WORKBOX_CPP_ZIP_QA_SDK_BIN}")
            message(FATAL_ERROR "ZIP QA requires separately verified NTFS and SDK directories; no fallback")
        endif()
        # Fault hooks never enter the product library. ZLIB is direct test-only
        # linkage so the runtime version and actual loaded library can be proven.
        add_executable(zip_metadata_checker_test tests/zip_metadata_checker_main.cpp src/zip_metadata_checker.cpp)
        target_include_directories(zip_metadata_checker_test PRIVATE src)
        target_compile_features(zip_metadata_checker_test PRIVATE cxx_std_20)
        target_compile_definitions(zip_metadata_checker_test PRIVATE WORKBOX_ZIP_METADATA_TEST)
        target_compile_options(zip_metadata_checker_test PRIVATE /utf-8)
        target_link_libraries(zip_metadata_checker_test PRIVATE LibArchive::LibArchive ZLIB::ZLIB bcrypt)
        add_test(NAME cpp_zip_metadata_checker
            COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/zip_metadata_checker_fixture.py"
                    --test "$<TARGET_FILE:zip_metadata_checker_test>" --sdk-bin "${WORKBOX_CPP_ZIP_QA_SDK_BIN}")
        set_tests_properties(cpp_zip_metadata_checker PROPERTIES TIMEOUT 220
            WORKING_DIRECTORY "${WORKBOX_CPP_ZIP_QA_NTFS_ROOT}")
    endif()
    if(TARGET native_webengine_login_trial)
        add_test(NAME cpp_optional_native_login_form
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_webengine_login_trial.py"
                    "$<TARGET_FILE:native_webengine_login_trial>")
        set_tests_properties(cpp_optional_native_login_form PROPERTIES TIMEOUT 135
            ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu")
    endif()
    add_executable(saved_login_trial_test experiments/saved_login_trial_test.cpp)
    target_compile_features(saved_login_trial_test PRIVATE cxx_std_20)
    if(MSVC)
        target_compile_options(saved_login_trial_test PRIVATE /W4 /WX)
    endif()
    add_test(NAME cpp_saved_login_decision_contract COMMAND saved_login_trial_test)
    if(TARGET native_webengine_loopback)
        add_test(NAME cpp_optional_native_webengine_snapshot
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_webengine_loopback.py"
                    "$<TARGET_FILE:native_webengine_loopback>")
        set_tests_properties(cpp_optional_native_webengine_snapshot PROPERTIES TIMEOUT 260
            ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu")
        add_test(NAME cpp_optional_native_webengine_session_recovery
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_webengine_session.py"
                    "$<TARGET_FILE:native_webengine_loopback>")
        set_tests_properties(cpp_optional_native_webengine_session_recovery PROPERTIES TIMEOUT 110
            ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu")
    endif()
    if(TARGET native_webengine_board_trial)
        add_test(NAME cpp_optional_native_webengine_board_recovery
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_webengine_board_trial.py"
                    "$<TARGET_FILE:native_webengine_board_trial>")
        set_tests_properties(cpp_optional_native_webengine_board_recovery PROPERTIES TIMEOUT 90
            ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu")
    endif()
    if(WORKBOX_CPP_LIBARCHIVE_PROBE)
        add_test(NAME cpp_optional_libarchive_zip_probe
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_libarchive_zip_probe.py"
                    "$<TARGET_FILE:workbox_libarchive_probe>")
        set_tests_properties(cpp_optional_libarchive_zip_probe PROPERTIES TIMEOUT 60)
        if(WORKBOX_CPP_ZIP_METADATA_CHECKER)
            set_tests_properties(cpp_optional_libarchive_zip_probe PROPERTIES
                WORKING_DIRECTORY "${WORKBOX_CPP_ZIP_QA_NTFS_ROOT}")
        endif()
    endif()
    find_package(Threads REQUIRED)
    add_executable(delivery_queue_test tests/delivery_queue_test.cpp src/delivery_queue.cpp)
    target_include_directories(delivery_queue_test PRIVATE src)
    target_compile_features(delivery_queue_test PRIVATE cxx_std_20)
    target_link_libraries(delivery_queue_test PRIVATE Threads::Threads)
    add_test(NAME cpp_delivery_queue_contract COMMAND delivery_queue_test)
    set_tests_properties(cpp_delivery_queue_contract PROPERTIES TIMEOUT 15)
    add_executable(delivery_attempt_journal_test experiments/delivery_attempt_journal_test.cpp)
    target_compile_features(delivery_attempt_journal_test PRIVATE cxx_std_20)
    if(WIN32)
        target_link_libraries(delivery_attempt_journal_test PRIVATE winsqlite3)
    else()
        target_link_libraries(delivery_attempt_journal_test PRIVATE SQLite::SQLite3)
    endif()
    add_test(NAME cpp_durable_attempt_journal
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_delivery_attempt_journal.py"
                "$<TARGET_FILE:delivery_attempt_journal_test>")
    set_tests_properties(cpp_durable_attempt_journal PROPERTIES TIMEOUT 20)
    if(WIN32)
        add_executable(ordinary_file_stage_test tests/ordinary_file_stage_test.cpp src/zip_source_integrity.cpp)
        target_include_directories(ordinary_file_stage_test PRIVATE src)
        target_compile_features(ordinary_file_stage_test PRIVATE cxx_std_20)
        target_compile_definitions(ordinary_file_stage_test PRIVATE WORKBOX_ORDINARY_STAGE_TEST)
        target_link_libraries(ordinary_file_stage_test PRIVATE bcrypt)
        if(MSVC)
            target_compile_options(ordinary_file_stage_test PRIVATE /utf-8)
        endif()
        add_test(NAME cpp_ordinary_file_stage COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_ordinary_stage.py" "$<TARGET_FILE:ordinary_file_stage_test>")
        set_tests_properties(cpp_ordinary_file_stage PROPERTIES TIMEOUT 60)

        add_executable(durable_ordinary_intake_test tests/durable_ordinary_intake_test.cpp
            src/durable_ordinary_intake.cpp src/zip_source_integrity.cpp)
        target_include_directories(durable_ordinary_intake_test PRIVATE src)
        target_compile_features(durable_ordinary_intake_test PRIVATE cxx_std_20)
        target_compile_definitions(durable_ordinary_intake_test PRIVATE WORKBOX_ORDINARY_STAGE_TEST WORKBOX_DURABLE_INTAKE_COPY_TEST)
        target_link_libraries(durable_ordinary_intake_test PRIVATE winsqlite3 bcrypt)
        if(MSVC)
            target_compile_options(durable_ordinary_intake_test PRIVATE /utf-8)
        endif()
        add_test(NAME cpp_native_durable_word_first_copy COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_durable_ordinary_intake.py" "$<TARGET_FILE:durable_ordinary_intake_test>")
        set_tests_properties(cpp_native_durable_word_first_copy PROPERTIES TIMEOUT 120)
    endif()

    add_executable(project_store_intake_projection_test tests/project_store_intake_projection_test.cpp)
    target_link_libraries(project_store_intake_projection_test PRIVATE workbox_project_store)
    add_test(NAME cpp_project_store_intake_projection
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/project_store_intake_fixture.py"
                "$<TARGET_FILE:project_store_intake_projection_test>")
    if(WORKBOX_CPP_XLSX_EXPORT_TRIAL)
        add_executable(project_table_export_test tests/project_table_export_test.cpp)
        target_link_libraries(project_table_export_test PRIVATE workbox_project_store)
        add_test(NAME cpp_selected_project_xlsx_trial COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_project_table_export.py" "$<TARGET_FILE:project_table_export_test>")
        set_tests_properties(cpp_selected_project_xlsx_trial PROPERTIES TIMEOUT 90)
    endif()
    add_executable(word_material_tail_test tests/word_material_tail_test.cpp)
    target_link_libraries(word_material_tail_test PRIVATE workbox_project_store)
    add_test(NAME cpp_known_word_material_tail_projection COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_word_material_tail.py" "$<TARGET_FILE:word_material_tail_test>")
    set_tests_properties(cpp_known_word_material_tail_projection PROPERTIES TIMEOUT 45)
    add_executable(project_store_merge_cycle_test tests/project_store_merge_cycle_test.cpp)
    target_link_libraries(project_store_merge_cycle_test PRIVATE workbox_project_store)
    if(NOT WIN32)
        target_link_libraries(project_store_merge_cycle_test PRIVATE SQLite::SQLite3)
    endif()
    add_test(NAME cpp_project_store_merge_cycle_guard
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_project_store_merge_cycle.py"
                "$<TARGET_FILE:project_store_merge_cycle_test>")
    set_tests_properties(cpp_project_store_merge_cycle_guard PROPERTIES TIMEOUT 120)
    add_executable(project_store_test tests/project_store_test.cpp)
    target_link_libraries(project_store_test PRIVATE workbox_project_store)
    add_test(NAME cpp_project_store_contract
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/create_fixture.py"
                --test "$<TARGET_FILE:project_store_test>" --verify-native-save)
    add_executable(delivery_history_test tests/delivery_history_test.cpp)
    target_link_libraries(delivery_history_test PRIVATE workbox_project_store)
    add_test(NAME cpp_local_project_delivery_history COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_delivery_history.py" --store "$<TARGET_FILE:delivery_history_test>")
    set_tests_properties(cpp_local_project_delivery_history PROPERTIES TIMEOUT 90)
    if(WORKBOX_CPP_BUILD_GUI)
        find_package(Qt6 6.8 REQUIRED COMPONENTS Test Network)
        if(WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA)
            add_executable(registered_workspace_manifest_test tests/registered_workspace_manifest_test.cpp
                src/registered_workspace_manifest.cpp)
            target_include_directories(registered_workspace_manifest_test PRIVATE src)
            target_compile_features(registered_workspace_manifest_test PRIVATE cxx_std_20)
            target_compile_options(registered_workspace_manifest_test PRIVATE /utf-8)
            target_link_libraries(registered_workspace_manifest_test PRIVATE Qt6::Core)
            add_test(NAME cpp_registered_workspace_manifest_contract COMMAND registered_workspace_manifest_test)
            set_tests_properties(cpp_registered_workspace_manifest_contract PROPERTIES TIMEOUT 15)
            add_executable(registered_workspace_win_window_test tests/registered_workspace_win_window_test.cpp)
            target_link_libraries(registered_workspace_win_window_test PRIVATE workbox_prototype_window Qt6::Test)
            add_test(NAME cpp_registered_workspace_win_owner
                COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_registered_workspace_win_entry.py"
                    "$<TARGET_FILE:WorkBoxCppPrototype>" "$<TARGET_FILE:registered_workspace_win_window_test>"
                    "${WORKBOX_CPP_REGISTERED_WIN_ROOT_CMAKE}")
            set_tests_properties(cpp_registered_workspace_win_owner PROPERTIES TIMEOUT 180 ENVIRONMENT "QT_QPA_PLATFORM=offscreen;PYTHONUTF8=1")
        endif()
        if(WORKBOX_CPP_MATERIAL_CHECK_TRIAL)
            add_executable(material_check_window_test tests/material_check_window_test.cpp)
            target_link_libraries(material_check_window_test PRIVATE workbox_prototype_window Qt6::Test)
            add_test(NAME cpp_local_material_check_trial COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_material_check_trial.py" "$<TARGET_FILE:material_check_window_test>")
            set_tests_properties(cpp_local_material_check_trial PROPERTIES TIMEOUT 90)
            add_executable(empty_delivery_review_window_test tests/empty_delivery_review_window_test.cpp)
            target_link_libraries(empty_delivery_review_window_test PRIVATE workbox_prototype_window Qt6::Test)
            if(WIN32)
                target_link_libraries(empty_delivery_review_window_test PRIVATE winsqlite3)
            else()
                target_link_libraries(empty_delivery_review_window_test PRIVATE SQLite::SQLite3)
            endif()
            add_test(NAME cpp_local_empty_delivery_review COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_empty_delivery_review.py" "$<TARGET_FILE:empty_delivery_review_window_test>")
            set_tests_properties(cpp_local_empty_delivery_review PROPERTIES TIMEOUT 90)
        endif()
        if(WORKBOX_CPP_XLSX_EXPORT_TRIAL)
            add_executable(project_table_export_window_test tests/project_table_export_window_test.cpp)
            target_link_libraries(project_table_export_window_test PRIVATE workbox_prototype_window Qt6::Test)
            add_test(NAME cpp_selected_project_xlsx_window_trial COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_project_table_export.py" "$<TARGET_FILE:project_table_export_window_test>" --qt)
            set_tests_properties(cpp_selected_project_xlsx_window_trial PROPERTIES TIMEOUT 90)
        endif()
        if(WIN32)
            # Anonymous Qt harness only; don't link the widget into the current app.
            # Same actual native implementations, with the existing COPY_TEST hook
            # only in this executable to pause a real copy while testing GUI responsiveness.
            add_executable(anonymous_qt_word_drop_test tests/anonymous_qt_word_drop_test.cpp
                src/anonymous_word_drop_widget.cpp src/project_store.cpp src/durable_ordinary_intake.cpp src/zip_source_integrity.cpp)
            target_include_directories(anonymous_qt_word_drop_test PRIVATE src)
            target_compile_features(anonymous_qt_word_drop_test PRIVATE cxx_std_20)
            target_compile_definitions(anonymous_qt_word_drop_test PRIVATE WORKBOX_ORDINARY_STAGE_TEST WORKBOX_DURABLE_INTAKE_COPY_TEST WORKBOX_ANON_QT_DROP_TEST)
            target_link_libraries(anonymous_qt_word_drop_test PRIVATE Qt6::Widgets Qt6::Test Threads::Threads winsqlite3 bcrypt)
            if(MSVC)
                target_compile_options(anonymous_qt_word_drop_test PRIVATE /utf-8)
            endif()
            add_test(NAME cpp_anonymous_qt_word_drop COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_anonymous_qt_word_drop.py" "$<TARGET_FILE:anonymous_qt_word_drop_test>")
            set_tests_properties(cpp_anonymous_qt_word_drop PROPERTIES TIMEOUT 120)

            # Actual existing PrototypeWindow, with disposable fixture-only
            # adapter, no change to WorkBoxCppPrototype's ordinary entry.
            add_executable(anonymous_word_board_test tests/anonymous_word_board_test.cpp
                src/anonymous_word_board.cpp src/anonymous_word_drop_widget.cpp src/project_store.cpp
                src/durable_ordinary_intake.cpp src/zip_source_integrity.cpp src/prototype_window.cpp
                src/delivery_history.cpp src/delivery_history_dialog.cpp
                src/delivery_queue.cpp src/tray_session.cpp src/startup_preference.cpp src/startup_settings_row.cpp)
            target_include_directories(anonymous_word_board_test PRIVATE src)
            target_compile_definitions(anonymous_word_board_test PRIVATE
                WORKBOX_ANONYMOUS_WORD_BOARD_FIXTURE WORKBOX_ORDINARY_STAGE_TEST
                WORKBOX_DURABLE_INTAKE_COPY_TEST WORKBOX_ANON_QT_DROP_TEST)
            target_link_libraries(anonymous_word_board_test PRIVATE workbox_original_site_snapshot
                Qt6::Widgets Qt6::Test Threads::Threads winsqlite3 bcrypt)
            if(WORKBOX_CPP_FLUENT_STYLE)
                target_link_libraries(anonymous_word_board_test PRIVATE workbox_fluent_appearance)
            endif()
            if(MSVC)
                target_compile_options(anonymous_word_board_test PRIVATE /utf-8)
            endif()
            add_test(NAME cpp_anonymous_same_board_word_drop COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_anonymous_word_board.py" "$<TARGET_FILE:anonymous_word_board_test>")
            set_tests_properties(cpp_anonymous_same_board_word_drop PROPERTIES TIMEOUT 150)
            add_test(NAME cpp_board_word_picker_restart COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_anonymous_word_board.py" "$<TARGET_FILE:anonymous_word_board_test>" --picker-cycle)
            set_tests_properties(cpp_board_word_picker_restart PROPERTIES TIMEOUT 90)
            add_test(NAME cpp_board_single_word_folder_restart COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_anonymous_word_board.py" "$<TARGET_FILE:anonymous_word_board_test>" --folder-cycle)
            set_tests_properties(cpp_board_single_word_folder_restart PROPERTIES TIMEOUT 110)
            add_test(NAME cpp_board_known_word_material_tail_restart COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_anonymous_word_board.py" "$<TARGET_FILE:anonymous_word_board_test>" --material-cycle)
            set_tests_properties(cpp_board_known_word_material_tail_restart PROPERTIES TIMEOUT 110)
        endif()
        add_executable(collaboration_http_test tests/collaboration_http_test.cpp src/collaboration_http.cpp)
        target_include_directories(collaboration_http_test PRIVATE src)
        target_compile_features(collaboration_http_test PRIVATE cxx_std_20)
        target_link_libraries(collaboration_http_test PRIVATE Qt6::Network)
        if(WIN32)
            target_link_libraries(collaboration_http_test PRIVATE winsqlite3)
        else()
            target_link_libraries(collaboration_http_test PRIVATE SQLite::SQLite3)
        endif()
        add_test(NAME cpp_collaboration_http_contract
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_collaboration_http.py"
                    "$<TARGET_FILE:collaboration_http_test>")
        set_tests_properties(cpp_collaboration_http_contract PROPERTIES TIMEOUT 55)
        add_executable(office_material_readback_trial experiments/office_material_readback_trial.cpp)
        target_link_libraries(office_material_readback_trial PRIVATE Qt6::Core Qt6::Network)
        if(MSVC)
            target_compile_options(office_material_readback_trial PRIVATE /utf-8 /W4 /WX)
        endif()
        add_test(NAME cpp_office_material_readback_trial
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_office_material_readback_trial.py"
                    "$<TARGET_FILE:office_material_readback_trial>")
        set_tests_properties(cpp_office_material_readback_trial PROPERTIES TIMEOUT 45)
        add_executable(delivery_transaction_bridge_test experiments/delivery_transaction_bridge_test.cpp)
        target_include_directories(delivery_transaction_bridge_test PRIVATE src)
        target_compile_features(delivery_transaction_bridge_test PRIVATE cxx_std_20)
        if(MSVC)
            target_compile_options(delivery_transaction_bridge_test PRIVATE /utf-8)
        endif()
        target_link_libraries(delivery_transaction_bridge_test PRIVATE workbox_prototype_window Qt6::Test)
        if(WIN32)
            add_dependencies(delivery_transaction_bridge_test office_material_readback_trial)
            add_test(NAME cpp_office_material_board_trial
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_office_material_readback_trial.py"
                        "$<TARGET_FILE:office_material_readback_trial>" --board-only "$<TARGET_FILE:delivery_transaction_bridge_test>")
            set_tests_properties(cpp_office_material_board_trial PROPERTIES TIMEOUT 85 RUN_SERIAL TRUE)
        endif()
        if(WORKBOX_CPP_SPDLOG_INCLUDE)
            target_include_directories(delivery_transaction_bridge_test SYSTEM PRIVATE "${WORKBOX_CPP_SPDLOG_INCLUDE}")
            target_compile_definitions(delivery_transaction_bridge_test PRIVATE WORKBOX_DELIVERY_TRIAL_LOGS)
            if(MSVC)
                target_compile_definitions(delivery_transaction_bridge_test PRIVATE SPDLOG_WCHAR_FILENAMES)
            endif()
            add_test(NAME cpp_optional_diagnostic_delivery
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/delivery_transaction_reference.py"
                        --exercise-ui-logged "$<TARGET_FILE:delivery_transaction_bridge_test>")
            set_tests_properties(cpp_optional_diagnostic_delivery PROPERTIES TIMEOUT 60)
        endif()
        add_test(NAME cpp_legacy_delivery_transaction_bridge
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/delivery_transaction_reference.py"
                    --exercise "$<TARGET_FILE:delivery_transaction_bridge_test>")
        add_test(NAME cpp_legacy_delivery_board_trial
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/delivery_transaction_reference.py"
                    --exercise-ui "$<TARGET_FILE:delivery_transaction_bridge_test>")
        set_tests_properties(cpp_legacy_delivery_transaction_bridge cpp_legacy_delivery_board_trial
            PROPERTIES TIMEOUT 60 ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
        if(WIN32)
            add_test(NAME cpp_native_pending_zip_site_proof
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/delivery_transaction_reference.py"
                        --exercise-site-proof "$<TARGET_FILE:project_window_test>")
            set_tests_properties(cpp_native_pending_zip_site_proof PROPERTIES TIMEOUT 60
                                 ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
        endif()
        foreach(wake_mode IN ITEMS queued fallback)
            add_test(NAME cpp_delivery_board_${wake_mode}
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/delivery_transaction_reference.py"
                        --exercise-ui "$<TARGET_FILE:delivery_transaction_bridge_test>")
            set_tests_properties(cpp_delivery_board_${wake_mode} PROPERTIES TIMEOUT 60
                ENVIRONMENT "QT_QPA_PLATFORM=offscreen;WORKBOX_CPP_DELIVERY_WAKE_TRIAL=${wake_mode}")
        endforeach()
        foreach(exit_trial IN ITEMS before after)
            add_test(NAME cpp_delivery_board_quit_${exit_trial}
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/delivery_transaction_reference.py"
                        --exercise-ui "$<TARGET_FILE:delivery_transaction_bridge_test>")
            set_tests_properties(cpp_delivery_board_quit_${exit_trial} PROPERTIES TIMEOUT 60
                ENVIRONMENT "QT_QPA_PLATFORM=offscreen;WORKBOX_CPP_DELIVERY_EXIT_TRIAL=${exit_trial}")
        endforeach()
        foreach(proof_trial IN ITEMS verified mismatch deferred inline-id)
            add_test(NAME cpp_delivery_proof_${proof_trial}
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/delivery_transaction_reference.py"
                        --exercise-ui "$<TARGET_FILE:delivery_transaction_bridge_test>")
            set_tests_properties(cpp_delivery_proof_${proof_trial} PROPERTIES TIMEOUT 60
                ENVIRONMENT "QT_QPA_PLATFORM=offscreen;WORKBOX_CPP_DELIVERY_PROOF_TRIAL=${proof_trial}")
        endforeach()
        add_executable(original_site_snapshot_test tests/original_site_snapshot_test.cpp)
        target_link_libraries(original_site_snapshot_test PRIVATE workbox_original_site_snapshot)
        if(WIN32)
            target_link_libraries(original_site_snapshot_test PRIVATE winsqlite3)
        else()
            target_link_libraries(original_site_snapshot_test PRIVATE SQLite::SQLite3)
        endif()
        add_test(NAME cpp_original_site_snapshot_contract COMMAND original_site_snapshot_test)
        add_test(NAME cpp_copied_site_start_restart_mock
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_copied_site_start_restart.py"
                    "$<TARGET_FILE:original_site_snapshot_test>")
        set_tests_properties(cpp_copied_site_start_restart_mock PROPERTIES TIMEOUT 20)
        add_executable(native_copy_start_loopback experiments/native_copy_start_loopback.cpp)
        target_link_libraries(native_copy_start_loopback PRIVATE workbox_original_site_snapshot workbox_project_store Qt6::Network)
        if(WIN32)
            target_link_libraries(native_copy_start_loopback PRIVATE winsqlite3)
        else()
            target_link_libraries(native_copy_start_loopback PRIVATE SQLite::SQLite3)
        endif()
        add_test(NAME cpp_copied_site_start_loopback
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_copy_start_loopback.py"
                "$<TARGET_FILE:native_copy_start_loopback>")
        set_tests_properties(cpp_copied_site_start_loopback PROPERTIES TIMEOUT 35)
        add_executable(original_site_status_trial experiments/original_site_status_trial.cpp)
        target_link_libraries(original_site_status_trial PRIVATE Qt6::Core Qt6::Network)
        add_test(NAME cpp_original_site_status_trial
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_original_site_status_trial.py"
                    "$<TARGET_FILE:original_site_status_trial>")
        set_tests_properties(cpp_original_site_status_trial PROPERTIES TIMEOUT 60)
        if(WORKBOX_CPP_WEBENGINE_PROBE)
            find_package(Qt6 6.8.3 EXACT REQUIRED COMPONENTS WebEngineWidgets)
            add_executable(native_webengine_copy_start experiments/native_copy_start_loopback.cpp)
            target_compile_definitions(native_webengine_copy_start PRIVATE WORKBOX_COPY_START_WEBENGINE_FIXTURE)
            target_link_libraries(native_webengine_copy_start PRIVATE workbox_original_site_snapshot
                workbox_project_store Qt6::WebEngineWidgets Qt6::Network)
            if(WIN32)
                target_link_libraries(native_webengine_copy_start PRIVATE winsqlite3)
            else()
                target_link_libraries(native_webengine_copy_start PRIVATE SQLite::SQLite3)
            endif()
            add_test(NAME cpp_optional_native_browser_copy_start
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_copy_start_loopback.py"
                    "$<TARGET_FILE:native_webengine_copy_start>" "--browser")
            set_tests_properties(cpp_optional_native_browser_copy_start PROPERTIES TIMEOUT 85
                ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
            add_executable(native_webengine_status_trial
                experiments/native_webengine_status_trial.cpp experiments/original_site_status_trial.cpp)
            target_compile_definitions(native_webengine_status_trial PRIVATE WORKBOX_STATUS_FIXTURE_LIBRARY)
            target_link_libraries(native_webengine_status_trial PRIVATE workbox_project_store Qt6::WebEngineWidgets Qt6::Network)
            if(MSVC)
                target_compile_options(native_webengine_status_trial PRIVATE /utf-8 /W4 /WX)
            endif()
            add_test(NAME cpp_optional_native_browser_status_trial
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_original_site_status_trial.py"
                        "$<TARGET_FILE:native_webengine_status_trial>" "--browser")
            set_tests_properties(cpp_optional_native_browser_status_trial PROPERTIES TIMEOUT 65)
            if(WIN32)
                add_test(NAME cpp_optional_real_archive_browser_status
                    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_archive_status_trial.py"
                            "$<TARGET_FILE:native_webengine_status_trial>")
                set_tests_properties(cpp_optional_real_archive_browser_status PROPERTIES TIMEOUT 65)
                add_test(NAME cpp_optional_real_file_archive_proof
                    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_archive_status_trial.py"
                            "$<TARGET_FILE:native_webengine_status_trial>" "--ordinary")
                set_tests_properties(cpp_optional_real_file_archive_proof PROPERTIES TIMEOUT 45)
                add_dependencies(delivery_transaction_bridge_test native_webengine_status_trial)
                add_test(NAME cpp_optional_native_board_archive_and_site_status
                    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_archive_status_trial.py"
                            "$<TARGET_FILE:native_webengine_status_trial>" "$<TARGET_FILE:delivery_transaction_bridge_test>")
                set_tests_properties(cpp_optional_native_board_archive_and_site_status PROPERTIES TIMEOUT 50)
            endif()
        endif()
        add_executable(original_site_identity_trial experiments/original_site_identity_trial.cpp)
        target_link_libraries(original_site_identity_trial PRIVATE workbox_original_site_snapshot)
        if(WIN32)
            target_link_libraries(original_site_identity_trial PRIVATE winsqlite3)
        else()
            target_link_libraries(original_site_identity_trial PRIVATE SQLite::SQLite3)
        endif()
        add_test(NAME cpp_original_site_existing_identity
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_original_site_identity_trial.py"
                    "$<TARGET_FILE:original_site_identity_trial>" "$<TARGET_FILE:project_window_test>")
        set_tests_properties(cpp_original_site_existing_identity PROPERTIES TIMEOUT 85)
        add_executable(material_pair_preview_test experiments/material_pair_preview_test.cpp)
        target_compile_features(material_pair_preview_test PRIVATE cxx_std_20)
        add_test(NAME cpp_material_pair_preview_contract COMMAND material_pair_preview_test)

        add_executable(project_window_test tests/project_window_test.cpp)
        target_link_libraries(project_window_test PRIVATE workbox_prototype_window Qt6::Test)
        add_executable(board_cross_lane_selection_test tests/board_cross_lane_selection_test.cpp)
        target_link_libraries(board_cross_lane_selection_test PRIVATE workbox_prototype_window Qt6::Test)
        add_test(NAME cpp_board_native_cross_lane_selection COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_board_cross_lane_selection.py" "$<TARGET_FILE:board_cross_lane_selection_test>")
        set_tests_properties(cpp_board_native_cross_lane_selection PROPERTIES TIMEOUT 85)
        if(WIN32)
            add_executable(delivery_history_window_test tests/delivery_history_window_test.cpp)
            target_link_libraries(delivery_history_window_test PRIVATE workbox_prototype_window Qt6::Test)
            add_test(NAME cpp_local_project_delivery_history_window COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_delivery_history.py" --qt "$<TARGET_FILE:delivery_history_window_test>")
            set_tests_properties(cpp_local_project_delivery_history_window PROPERTIES TIMEOUT 90)
        endif()
        if(WORKBOX_CPP_FLUENT_STYLE)
            add_executable(fluent_workspace_product_test tests/fluent_workspace_product_test.cpp)
            target_link_libraries(fluent_workspace_product_test PRIVATE workbox_prototype_window Qt6::Test)
            target_compile_features(fluent_workspace_product_test PRIVATE cxx_std_20)
            if(MSVC)
                target_compile_options(fluent_workspace_product_test PRIVATE /utf-8)
            endif()
            add_test(NAME cpp_fluent_workspace_product
                COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_fluent_workspace_product.py"
                    "$<TARGET_FILE:fluent_workspace_product_test>")
            set_tests_properties(cpp_fluent_workspace_product PROPERTIES TIMEOUT 100 ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
            if(WORKBOX_CPP_FLUENT_DATAGRID)
                add_executable(fluent_datagrid_product_test tests/fluent_datagrid_product_test.cpp)
                target_link_libraries(fluent_datagrid_product_test PRIVATE workbox_prototype_window Qt6::Test)
                target_compile_features(fluent_datagrid_product_test PRIVATE cxx_std_20)
                if(MSVC)
                    target_compile_options(fluent_datagrid_product_test PRIVATE /utf-8)
                endif()
                add_test(NAME cpp_fluent_datagrid_product
                    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_fluent_workspace_product.py"
                        "$<TARGET_FILE:fluent_datagrid_product_test>")
                set_tests_properties(cpp_fluent_datagrid_product PROPERTIES TIMEOUT 100 ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
            endif()
        endif()
        if(TARGET native_webengine_loopback)
            add_test(NAME cpp_optional_native_main_board
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_main_board.py"
                        "$<TARGET_FILE:WorkBoxCppPrototype>")
            set_tests_properties(cpp_optional_native_main_board PROPERTIES TIMEOUT 75
                ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu")
            add_test(NAME cpp_optional_native_browser_project_import
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_webengine_project_import.py"
                    "$<TARGET_FILE:native_webengine_loopback>" "$<TARGET_FILE:original_site_identity_trial>"
                    "$<TARGET_FILE:project_window_test>")
            set_tests_properties(cpp_optional_native_browser_project_import PROPERTIES TIMEOUT 85
                ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu")
            add_test(NAME cpp_optional_same_window_project_import
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_native_webengine_project_import.py"
                    "$<TARGET_FILE:native_webengine_loopback>" "$<TARGET_FILE:original_site_identity_trial>"
                    "$<TARGET_FILE:project_window_test>" --same-window)
            set_tests_properties(cpp_optional_same_window_project_import PROPERTIES TIMEOUT 85
                ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu")
        endif()
        add_executable(tray_session_test tests/tray_session_test.cpp)
        target_include_directories(tray_session_test PRIVATE src)
        target_link_libraries(tray_session_test PRIVATE workbox_prototype_window Qt6::Test)
        add_test(NAME cpp_tray_session_lifecycle COMMAND tray_session_test)
        add_executable(startup_preference_test tests/startup_preference_test.cpp)
        set_target_properties(startup_preference_test PROPERTIES AUTOMOC ON)
        target_compile_features(startup_preference_test PRIVATE cxx_std_20)
        target_include_directories(startup_preference_test PRIVATE src)
        target_link_libraries(startup_preference_test PRIVATE workbox_prototype_window Qt6::Test)
        if(MSVC)
            target_compile_options(startup_preference_test PRIVATE /utf-8)
        endif()
        add_test(NAME cpp_startup_preference_contract COMMAND startup_preference_test)
        set_tests_properties(cpp_startup_preference_contract PROPERTIES TIMEOUT 10 ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
        set_tests_properties(cpp_tray_session_lifecycle PROPERTIES TIMEOUT 10 ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
        add_test(NAME cpp_tray_launch_guard
                 COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/tray_launch_test.py"
                         "$<TARGET_FILE:WorkBoxCppPrototype>")
        set_tests_properties(cpp_tray_launch_guard PROPERTIES TIMEOUT 20 ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
        if(WORKBOX_CPP_SPDLOG_INCLUDE)
            add_executable(diagnostic_window_trial experiments/diagnostic_window_trial.cpp)
            target_compile_features(diagnostic_window_trial PRIVATE cxx_std_20)
            target_include_directories(diagnostic_window_trial SYSTEM PRIVATE "${WORKBOX_CPP_SPDLOG_INCLUDE}")
            target_link_libraries(diagnostic_window_trial PRIVATE workbox_prototype_window Qt6::Test)
            if(MSVC)
                target_compile_options(diagnostic_window_trial PRIVATE /utf-8 /W4)
                target_compile_definitions(diagnostic_window_trial PRIVATE SPDLOG_WCHAR_FILENAMES)
            endif()
            add_test(NAME cpp_optional_diagnostic_window
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/experiments/test_diagnostic_window_trial.py"
                        "$<TARGET_FILE:diagnostic_window_trial>")
            set_tests_properties(cpp_optional_diagnostic_window PROPERTIES TIMEOUT 85)
        endif()
        add_test(NAME cpp_project_window_contract
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/create_fixture.py"
                    --test "$<TARGET_FILE:project_window_test>" --extra-projects 695 --verify-original-groups)
        set_tests_properties(cpp_project_window_contract PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")
        add_test(NAME cpp_first_project_list_paint
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/startup_probe.py"
                "$<TARGET_FILE:WorkBoxCppPrototype>")
        set_tests_properties(cpp_first_project_list_paint PROPERTIES TIMEOUT 100)
    endif()
endif()
