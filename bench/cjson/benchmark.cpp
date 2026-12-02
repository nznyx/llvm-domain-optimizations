#include <cJSON.h>
#include <cstdint>
#include <optional>
#include <string_view>

std::optional<std::uint64_t> parse(std::string_view input) {
    const char *end = nullptr;
    cJSON *doc = cJSON_ParseWithLengthOpts(input.data(), input.size() + 1, &end, true);
    if (!doc) return std::nullopt;
    const auto size = cJSON_GetArraySize(doc);
    cJSON_Delete(doc);
    return 1 + static_cast<std::uint64_t>(size);
}
