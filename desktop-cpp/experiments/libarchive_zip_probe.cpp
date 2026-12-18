#include <archive.h>
#include <archive_entry.h>

#include <cstddef>
#include <cstdint>
#include <memory>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace workbox::zip_probe {

enum class State { valid, invalid, unsafeMember, overBudget };
struct Inspection {
    State state;
    std::vector<std::string> names;
};

bool safeMember(std::string_view path, bool directory)
{
    if (directory && path.ends_with('/')) path.remove_suffix(1);
    if (path.empty() || path.size() > 4096 || path.starts_with('/') ||
            path.find_first_of("\\:") != std::string_view::npos) return false;
    while (!path.empty()) {
        const auto cut = path.find('/');
        const auto part = path.substr(0, cut);
        if (part.empty() || part == "." || part == ".." || part.ends_with('.') || part.ends_with(' ')) return false;
        for (const unsigned char character : part) {
            if (character < 32 || character == 127) return false;
        }
        if (cut == std::string_view::npos) return true;
        path.remove_prefix(cut + 1);
    }
    return false;
}

// Isolated read-only API probe. A caller supplies already authorized, bounded
// bytes. Never inflate file contents, execute members, change permissions or extract.
Inspection inspect(std::span<const std::byte> bytes)
{
    constexpr std::size_t maxCompressed = 32u * 1024 * 1024;
    constexpr std::uint64_t maxDeclared = 512u * 1024 * 1024;
    constexpr std::size_t maxMembers = 4096;
    if (bytes.size() > maxCompressed) return {State::overBudget, {}};
    if (bytes.empty()) return {State::invalid, {}};
    std::unique_ptr<archive, decltype(&archive_read_free)> reader(archive_read_new(), archive_read_free);
    if (!reader || archive_read_support_filter_none(reader.get()) != ARCHIVE_OK ||
            archive_read_support_format_zip_seekable(reader.get()) != ARCHIVE_OK ||
            archive_read_open_memory(reader.get(), bytes.data(), bytes.size()) != ARCHIVE_OK) return {State::invalid, {}};
    std::vector<std::string> names;
    std::uint64_t total = 0;
    archive_entry* entry = nullptr;
    for (;;) {
        const auto status = archive_read_next_header(reader.get(), &entry);
        if (status == ARCHIVE_EOF) return names.empty() ? Inspection{State::invalid, {}}
                                                       : Inspection{State::valid, std::move(names)};
        if (status != ARCHIVE_OK || !entry) return {State::invalid, {}};
        if (names.size() == maxMembers) return {State::overBudget, {}};
        const auto type = archive_entry_filetype(entry);
        const auto directory = type == AE_IFDIR;
        const auto* name = archive_entry_pathname_utf8(entry);
        if (!name || (type != AE_IFREG && !directory) || archive_entry_is_encrypted(entry) != 0 ||
                archive_entry_symlink(entry) || archive_entry_hardlink(entry) || !safeMember(name, directory))
            return {State::unsafeMember, {}};
        const auto size = archive_entry_size(entry);
        if (size < 0 || static_cast<std::uint64_t>(size) > maxDeclared - total) return {State::overBudget, {}};
        total += static_cast<std::uint64_t>(size);
        names.emplace_back(name);
        if (archive_read_data_skip(reader.get()) != ARCHIVE_OK) return {State::invalid, {}};
    }
}

}  // namespace workbox::zip_probe
