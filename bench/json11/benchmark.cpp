#include <json11.hpp>
#include <cstdint>
#include <optional>
#include <string>

std::optional<std::uint64_t> parse(const std::string &input) {
    std::string error;
    auto doc = json11::Json::parse(input, error);
    if (!error.empty()) return std::nullopt;
    return 1 + doc.array_items().size() + doc.object_items().size();
}
