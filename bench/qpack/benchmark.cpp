#include "qpack.h"
#include "qpack_decode.h"
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string_view>

namespace nghttp3 {
Config config{};
}

static std::uint64_t number(std::string_view &input, std::size_t bytes) {
    std::uint64_t value = 0;
    for (unsigned char c : input.substr(0, bytes)) value = (value << 8) | c;
    input.remove_prefix(bytes);
    return value;
}

std::optional<std::uint64_t> parse(std::string_view input) {
    nghttp3::Decoder decoder(4096, 100);
    if (decoder.init()) throw std::runtime_error("QPACK allocation failed");

    std::uint64_t result = 0;
    auto consume = [&](const nghttp3::Headers &fields) {
        for (const auto &[name, value] : fields) {
            result += 1 + 17 * name.size() + 31 * value.size();
            if (!name.empty()) result += static_cast<unsigned char>(name.front());
            if (!value.empty()) result += static_cast<unsigned char>(value.back());
        }
    };
    while (!input.empty()) {
        if (input.size() < 12) return std::nullopt;
        auto id = number(input, 8), size = number(input, 4);
        if (id > std::numeric_limits<std::int64_t>::max() || !size || size > input.size())
            return std::nullopt;
        // The upstream example advances pointers in nghttp3_buf but only reads the bytes.
        auto *data = reinterpret_cast<std::uint8_t *>(const_cast<char *>(input.data()));
        nghttp3_buf wire;
        wire.begin = wire.pos = data;
        wire.end = wire.last = data + size;
        input.remove_prefix(size);
        if (id == 0) {
            if (decoder.read_encoder(&wire)) return std::nullopt;
            while (decoder.get_num_blocked()) {
                auto [stream, fields, status] = decoder.process_blocked();
                if (status) return std::nullopt;
                if (stream == -1) break;
                consume(fields);
            }
        } else {
            auto [fields, status] = decoder.read_request(&wire, static_cast<std::int64_t>(id));
            if (status < 0) return std::nullopt;
            if (status == 0) consume(fields);
        }
    }
    if (decoder.get_num_blocked()) return std::nullopt;
    return result;
}
