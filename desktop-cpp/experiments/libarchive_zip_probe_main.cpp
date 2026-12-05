#include "libarchive_zip_probe.cpp"

#include <clocale>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <system_error>

#ifdef _WIN32
int wmain(int argc, wchar_t** argv)
#else
int main(int argc, char** argv)
#endif
{
    if (argc != 2) return 2;
#ifdef _WIN32
    std::setlocale(LC_ALL, ".UTF-8");
#else
    std::setlocale(LC_ALL, "");
#endif
    const auto input = std::filesystem::path(argv[1]);
    std::error_code error;
    const auto size = std::filesystem::file_size(input, error);
    if (error || size > (32u * 1024 * 1024)) return 2;
    std::ifstream source(input, std::ios::binary);
    if (!source) return 2;
    std::vector<char> bytes(static_cast<std::size_t>(size));
    if (!source.read(bytes.data(), static_cast<std::streamsize>(bytes.size())) ||
            source.peek() != std::char_traits<char>::eof()) return 2;
    auto result = workbox::zip_probe::inspect(std::as_bytes(std::span(bytes)));
    std::cout << static_cast<int>(result.state) << '\n';
    for (auto& name : result.names) std::cout << name << '\n';
}
