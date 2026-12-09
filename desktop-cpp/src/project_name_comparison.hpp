#pragma once

#include <optional>
#include <string>
#include <string_view>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <icu.h>

#include <array>
#include <bit>
#include <utility>

namespace workbox::prototype::detail {
class SystemNameIcu {
public:
    SystemNameIcu() noexcept :
        module_(LoadLibraryExW(L"icu.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32)) {}
    ~SystemNameIcu() { if (module_) FreeLibrary(module_); }
    SystemNameIcu(const SystemNameIcu&) = delete;
    SystemNameIcu& operator=(const SystemNameIcu&) = delete;
    template<class Function> Function get(const char* name) const noexcept {
        return module_ ? std::bit_cast<Function>(GetProcAddress(module_, name)) : nullptr;
    }
private:
    HMODULE module_{};
};
}
#endif

namespace workbox::prototype {
inline std::optional<std::string> comparisonProjectName(std::string_view title)
{
#ifndef _WIN32
    (void)title;
    return std::nullopt;
#else
    // Keep the application's startup independent of ICU availability on older Windows.
    static const detail::SystemNameIcu system;
    static const auto version = system.get<decltype(&::u_getUnicodeVersion)>("u_getUnicodeVersion");
    static const auto spaceProperty = system.get<decltype(&::u_isUWhiteSpace)>("u_isUWhiteSpace");
    static const auto charAge = system.get<decltype(&::u_charAge)>("u_charAge");
    static const auto normInstance = system.get<decltype(&::unorm2_getNFKCInstance)>("unorm2_getNFKCInstance");
    static const auto normalize = system.get<decltype(&::unorm2_normalize)>("unorm2_normalize");
    static const auto charType = system.get<decltype(&::u_charType)>("u_charType");
    static const auto fold = system.get<decltype(&::u_strFoldCase)>("u_strFoldCase");
    if (!version || !spaceProperty || !charAge || !normInstance || !normalize || !charType || !fold)
        return std::nullopt;
    if (title.empty() || title.size() > 32768 || title.find('\0') != std::string_view::npos)
        return std::nullopt;
    UVersionInfo unicode {};
    version(unicode);
    if (unicode[0] < 14) return std::nullopt;
    const auto whitespace = [](UChar32 ch) {
        return spaceProperty(ch) || (ch >= 0x1c && ch <= 0x1f);
    };
    const auto get = [](const auto& s, int32_t i) {
        UChar32 ch {};
        U16_NEXT(s.data(), i, static_cast<int32_t>(s.size()), ch);
        return std::pair{ch, i};
    };
    const auto n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, title.data(),
                                        static_cast<int>(title.size()), nullptr, 0);
    if (!n) return std::nullopt;
    std::wstring wide(n, L'\0');
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, title.data(),
                           static_cast<int>(title.size()), wide.data(), n) != n)
        return std::nullopt;
    using Utf16 = std::basic_string<UChar>;
    const Utf16 raw(wide.begin(), wide.end());
    int32_t start = -1, end = 0, seen = 0, firstScalar = 0, lastScalar = 0;
    for (int32_t i = 0; i < n; ) {
        const auto [ch, next] = get(raw, i);
        UVersionInfo age {};
        charAge(ch, age);
        if (!age[0] || age[0] > 14) return std::nullopt;
        if (!whitespace(ch)) {
            if (start < 0) { start = i; firstScalar = seen; }
            end = next;
            lastScalar = seen;
        }
        i = next;
        ++seen;
    }
    if (start < 0 || lastScalar - firstScalar + 1 > 200) return std::nullopt;
    std::array<UChar, 8192> buffer {};
    UErrorCode status = U_ZERO_ERROR;
    const auto* nfkc = normInstance(&status);
    if (U_FAILURE(status) || !nfkc) return std::nullopt;
    const auto size = normalize(nfkc, raw.data() + start, end - start, buffer.data(),
                                       static_cast<int32_t>(buffer.size()), &status);
    if (U_FAILURE(status) || size <= 0) return std::nullopt;
    const Utf16 normalized(buffer.data(), size);
    Utf16 compact;
    bool space = false;
    for (int32_t i = 0; i < size; ) {
        const auto [ch, next] = get(normalized, i);
        if (whitespace(ch)) space = !compact.empty();
        else {
            if (space) compact.push_back(' ');
            compact.append(normalized, i, next - i);
            space = false;
        }
        i = next;
    }
    const auto length = static_cast<int32_t>(compact.size());
    const auto at = [&](int32_t i, UChar c) {
        if (i >= length) return false;
        const auto current = compact[i];
        return current == c || (c >= 'a' && c <= 'z' && current == c - ('a' - 'A'));
    };
    const auto delimiter = [&](int32_t i) {return i == length || at(i, '_');};
    const auto skipDigits = [&](int32_t i) {
        while (i < length) {
            const auto [ch, next] = get(compact, i);
            if (charType(ch) != U_DECIMAL_DIGIT_NUMBER) break;
            i = next;
        }
        return i;
    };
    const auto appSuffix = [&](int32_t i) {
        if (!at(i, 'a') || !at(i + 1, 'p') || !at(i + 2, 'p')) return false;
        i += 3;
        if (delimiter(i)) return true;
        if (at(i, ' ')) ++i;
        if (at(i, 'v')) ++i;
        auto j = skipDigits(i);
        if (j == i) return false;
        while (at(j, '.')) {
            const auto k = skipDigits(j + 1);
            if (k == j + 1) return false;
            j = k;
        }
        return delimiter(j);
    };
    Utf16 appNormalized;
    for (int32_t i = 0; i < length; ++i)
        if (compact[i] != ' ' || !appSuffix(i + 1)) appNormalized.push_back(compact[i]);
    const auto foldedLength = fold(buffer.data(), static_cast<int32_t>(buffer.size()),
                                           appNormalized.data(), static_cast<int32_t>(appNormalized.size()),
                                           U_FOLD_CASE_DEFAULT, &status);
    if (U_FAILURE(status) || foldedLength <= 0) return std::nullopt;
    const std::wstring result(buffer.data(), buffer.data() + foldedLength);
    const auto inputLength = static_cast<int>(result.size());
    const auto bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, result.data(),
                                           inputLength, nullptr, 0, nullptr, nullptr);
    if (!bytes) return std::nullopt;
    std::string utf8(bytes, '\0');
    if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, result.data(), inputLength,
                           utf8.data(), bytes, nullptr, nullptr) != bytes)
        return std::nullopt;
    return utf8;
#endif
}
}  // namespace workbox::prototype
