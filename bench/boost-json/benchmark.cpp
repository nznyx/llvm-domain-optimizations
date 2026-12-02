#include <boost/json/src.hpp>
#include <cstdint>
#include <optional>
#include <string_view>

std::optional<std::uint64_t> parse(std::string_view input) {
    boost::system::error_code error;
    auto doc = boost::json::parse(input, error);
    if (error) return std::nullopt;
    if (doc.is_object()) return 1 + doc.as_object().size();
    if (doc.is_array()) return 1 + doc.as_array().size();
    return 1;
}
