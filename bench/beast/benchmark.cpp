#include <boost/asio/buffer.hpp>
#include <boost/beast/http.hpp>
#include <cstdint>
#include <optional>
#include <string_view>

std::optional<std::uint64_t> parse(std::string_view input) {
    namespace http = boost::beast::http;
    std::uint64_t result = 0;
    while (!input.empty()) {
        http::request_parser<http::empty_body> parser;
        parser.skip(true); // QIF carries headers only.
        boost::system::error_code ec;
        auto consumed = parser.put(boost::asio::buffer(input.data(), input.size()), ec);
        if (ec || !consumed || !parser.is_done())
            return std::nullopt;
        result += parser.get().target().size() + parser.get().version();
        for (const auto &field : parser.get())
            result += field.name_string().size() + field.value().size();
        input.remove_prefix(consumed);
    }
    return result;
}
