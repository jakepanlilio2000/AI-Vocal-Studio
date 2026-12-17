#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <variant>

namespace avs::core {

constexpr size_t MAX_NDJSON_LINE_BYTES = 65536;

enum class MessageType {
    Request,
    Progress,
    Response,
    Error
};

struct RequestEnvelope {
    uint64_t request_id{0};
    std::string method;
    std::string params_json;
};

struct ProgressEnvelope {
    uint64_t request_id{0};
    double fraction{0.0};
    std::string stage;
    std::string message;
};

struct ResponseEnvelope {
    uint64_t request_id{0};
    std::string result_json;
};

struct ErrorEnvelope {
    uint64_t request_id{0};
    int32_t code{0};
    std::string message;
    std::string data_json;
};

using Envelope = std::variant<RequestEnvelope, ProgressEnvelope, ResponseEnvelope, ErrorEnvelope>;

class RequestIdTracker {
public:
    constexpr RequestIdTracker() noexcept : last_seen_id_(0), has_seen_any_(false) {}

    [[nodiscard]] bool validate_and_record(uint64_t request_id) noexcept {
        if (has_seen_any_ && request_id <= last_seen_id_) {
            return false;
        }
        last_seen_id_ = request_id;
        has_seen_any_ = true;
        return true;
    }

    [[nodiscard]] constexpr uint64_t last_seen_id() const noexcept { return last_seen_id_; }
    void reset() noexcept { last_seen_id_ = 0; has_seen_any_ = false; }

private:
    uint64_t last_seen_id_;
    bool has_seen_any_;
};

class NdjsonCodec {
public:
    [[nodiscard]] static std::string serialize(const Envelope& envelope);
    [[nodiscard]] static Envelope deserialize(std::string_view line);
    static void validate_json_no_duplicate_keys(std::string_view json_str);
};

} // namespace avs::core

