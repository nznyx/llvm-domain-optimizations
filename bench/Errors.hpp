#pragma once

#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

// The driver owns the entire stream and validates labels before timing.
// Each record is a little-endian uint32 size, a rejection flag and the input.
template <class Parse>
int measureErrors(int argc, char **argv, Parse parse) {
    if (argc != 4) throw std::runtime_error("usage: BENCH --errors REPEATS STREAM");
    const int repeats = std::stoi(argv[2]);
    if (repeats < 1) throw std::runtime_error("expected a positive repeat count");
    std::ifstream file(argv[3], std::ios::binary);
    if (!file) throw std::runtime_error(argv[3]);
    const std::string bytes{std::istreambuf_iterator<char>(file), {}};
    std::string_view wire(bytes);

    struct Message {
        std::string input;
        bool rejected;
    };
    std::vector<Message> messages;
    while (!wire.empty()) {
        if (wire.size() < 5) throw std::runtime_error("truncated stream header");
        std::uint32_t size = 0;
        for (unsigned index = 0; index < 4; ++index)
            size |= std::uint32_t(static_cast<unsigned char>(wire[index])) << (8 * index);
        const auto label = static_cast<unsigned char>(wire[4]);
        wire.remove_prefix(5);
        if (!size || size > wire.size() || label > 1)
            throw std::runtime_error("invalid stream record");
        messages.push_back({std::string(wire.substr(0, size)), label == 1});
        wire.remove_prefix(size);
    }
    if (messages.empty()) throw std::runtime_error("empty stream");

    std::uint64_t expected = 0, expectedErrors = 0;
    for (std::size_t i = 0; i < messages.size(); ++i) {
        const auto &message = messages[i];
        const auto result = parse(message.input);
        if (result.has_value() == message.rejected)
            throw std::runtime_error("unexpected acceptance at stream record " + std::to_string(i));
        expectedErrors += !result;
        expected += result.value_or(0);
    }

    std::uint64_t sum = 0, errors = 0;
    const auto start = std::chrono::steady_clock::now();
    for (int repeat = 0; repeat < repeats; ++repeat)
        for (const auto &message : messages) {
            asm volatile("" ::: "memory");
            const auto result = parse(message.input);
            errors += !result;
            sum += result.value_or(0);
        }
    const auto end = std::chrono::steady_clock::now();
    if (sum != expected * repeats || errors != expectedErrors * repeats)
        throw std::runtime_error("inconsistent mixed-stream parse");
    std::cout << std::chrono::duration<double, std::milli>(end - start).count()
              << ' ' << sum << ' ' << errors << '\n';
    return 0;
}
