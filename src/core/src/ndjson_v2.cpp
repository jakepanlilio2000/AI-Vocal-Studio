#include "avs/core/ndjson_v2.hpp"
#include <algorithm>
#include <cctype>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <unordered_set>
#include <vector>

namespace avs::core {

namespace {

class JsonKeyValidator {
public:
    explicit JsonKeyValidator(std::string_view input) : input_(input), pos_(0) {}

    void validate() {
        skip_whitespace();
        if (pos_ >= input_.size()) {
            throw std::invalid_argument("Empty JSON input");
        }
        parse_value();
        skip_whitespace();
        if (pos_ < input_.size()) {
            throw std::invalid_argument("Unexpected trailing characters in JSON");
        }
    }

private:
    void skip_whitespace() {
        while (pos_ < input_.size() && std::isspace(static_cast<unsigned char>(input_[pos_]))) {
            ++pos_;
        }
    }

    char peek() {
        skip_whitespace();
        if (pos_ >= input_.size()) {
            throw std::invalid_argument("Unexpected end of JSON input");
        }
        return input_[pos_];
    }

    char get() {
        char c = peek();
        ++pos_;
        return c;
    }

    void expect(char expected) {
        char c = get();
        if (c != expected) {
            std::string msg = "Expected '";
            msg += expected;
            msg += "' but found '";
            msg += c;
            msg += "'";
            throw std::invalid_argument(msg);
        }
    }

    void parse_value() {
        char c = peek();
        if (c == '{') {
            parse_object();
        } else if (c == '[') {
            parse_array();
        } else if (c == '"') {
            parse_string();
        } else if (c == 't' || c == 'f' || c == 'n') {
            parse_literal();
        } else if (c == '-' || std::isdigit(static_cast<unsigned char>(c))) {
            parse_number();
        } else {
            throw std::invalid_argument(std::string("Unexpected character in JSON value: ") + c);
        }
    }

    void parse_object() {
        expect('{');
        skip_whitespace();
        if (peek() == '}') {
            get();
            return;
        }

        std::unordered_set<std::string> seen_keys;
        while (true) {
            skip_whitespace();
            if (peek() != '"') {
                throw std::invalid_argument("Expected string key in JSON object");
            }
            std::string key = parse_string();
            if (!seen_keys.insert(key).second) {
                throw std::invalid_argument("Duplicate JSON key rejected: " + key);
            }

            skip_whitespace();
            expect(':');
            skip_whitespace();
            parse_value();
            skip_whitespace();

            char next = get();
            if (next == '}') {
                break;
            } else if (next != ',') {
                throw std::invalid_argument("Expected ',' or '}' in JSON object");
            }
        }
    }

    void parse_array() {
        expect('[');
        skip_whitespace();
        if (peek() == ']') {
            get();
            return;
        }

        while (true) {
            skip_whitespace();
            parse_value();
            skip_whitespace();

            char next = get();
            if (next == ']') {
                break;
            } else if (next != ',') {
                throw std::invalid_argument("Expected ',' or ']' in JSON array");
            }
        }
    }

    std::string parse_string() {
        expect('"');
        std::string result;
        while (pos_ < input_.size()) {
            char c = input_[pos_++];
            if (c == '"') {
                return result;
            } else if (c == '\\') {
                if (pos_ >= input_.size()) {
                    throw std::invalid_argument("Incomplete escape sequence in JSON string");
                }
                char esc = input_[pos_++];
                if (esc == '"' || esc == '\\' || esc == '/') {
                    result += esc;
                } else if (esc == 'b') {
                    result += '\b';
                } else if (esc == 'f') {
                    result += '\f';
                } else if (esc == 'n') {
                    result += '\n';
                } else if (esc == 'r') {
                    result += '\r';
                } else if (esc == 't') {
                    result += '\t';
                } else if (esc == 'u') {
                    if (pos_ + 4 > input_.size()) {
                        throw std::invalid_argument("Incomplete unicode escape in JSON string");
                    }
                    pos_ += 4;
                    result += '?';
                } else {
                    throw std::invalid_argument("Invalid escape character in JSON string");
                }
            } else {
                result += c;
            }
        }
        throw std::invalid_argument("Unterminated string in JSON");
    }

    void parse_literal() {
        if (input_.substr(pos_, 4) == "true") {
            pos_ += 4;
        } else if (input_.substr(pos_, 5) == "false") {
            pos_ += 5;
        } else if (input_.substr(pos_, 4) == "null") {
            pos_ += 4;
        } else {
            throw std::invalid_argument("Unrecognized literal in JSON");
        }
    }

    void parse_number() {
        size_t start = pos_;
        if (pos_ < input_.size() && input_[pos_] == '-') {
            ++pos_;
        }
        while (pos_ < input_.size() && std::isdigit(static_cast<unsigned char>(input_[pos_]))) {
            ++pos_;
        }
        if (pos_ < input_.size() && input_[pos_] == '.') {
            ++pos_;
            while (pos_ < input_.size() && std::isdigit(static_cast<unsigned char>(input_[pos_]))) {
                ++pos_;
            }
        }
        if (pos_ < input_.size() && (input_[pos_] == 'e' || input_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < input_.size() && (input_[pos_] == '+' || input_[pos_] == '-')) {
                ++pos_;
            }
            while (pos_ < input_.size() && std::isdigit(static_cast<unsigned char>(input_[pos_]))) {
                ++pos_;
            }
        }
        if (start == pos_) {
            throw std::invalid_argument("Invalid number in JSON");
        }
    }

    std::string_view input_;
    size_t pos_;
};

std::string escape_string(std::string_view s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        if (c == '"') out += "\\\"";
        else if (c == '\\') out += "\\\\";
        else if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else if (c == '\t') out += "\\t";
        else out += c;
    }
    return out;
}

} // namespace

void NdjsonCodec::validate_json_no_duplicate_keys(std::string_view json_str) {
    JsonKeyValidator validator(json_str);
    validator.validate();
}

std::string NdjsonCodec::serialize(const Envelope& envelope) {
    std::ostringstream oss;

    std::visit([&oss](const auto& env) {
        using T = std::decay_t<decltype(env)>;
        if constexpr (std::is_same_v<T, RequestEnvelope>) {
            oss << "{\"type\":\"request\",\"id\":" << env.request_id
                << ",\"method\":\"" << escape_string(env.method)
                << "\",\"params\":" << (env.params_json.empty() ? "{}" : env.params_json)
                << "}";
        } else if constexpr (std::is_same_v<T, ProgressEnvelope>) {
            oss << "{\"type\":\"progress\",\"id\":" << env.request_id
                << ",\"fraction\":" << std::fixed << std::setprecision(4) << env.fraction
                << ",\"stage\":\"" << escape_string(env.stage)
                << "\",\"message\":\"" << escape_string(env.message)
                << "\"}";
        } else if constexpr (std::is_same_v<T, ResponseEnvelope>) {
            oss << "{\"type\":\"response\",\"id\":" << env.request_id
                << ",\"result\":" << (env.result_json.empty() ? "{}" : env.result_json)
                << "}";
        } else if constexpr (std::is_same_v<T, ErrorEnvelope>) {
            oss << "{\"type\":\"error\",\"id\":" << env.request_id
                << ",\"code\":" << env.code
                << ",\"message\":\"" << escape_string(env.message)
                << "\",\"data\":" << (env.data_json.empty() ? "{}" : env.data_json)
                << "}";
        }
    }, envelope);

    std::string line = oss.str() + "\n";
    if (line.size() > MAX_NDJSON_LINE_BYTES) {
        throw std::length_error("Serialized line exceeds maximum allowed limit of 65536 bytes (actual: " + std::to_string(line.size()) + ")");
    }
    return line;
}

Envelope NdjsonCodec::deserialize(std::string_view line) {
    if (line.size() > MAX_NDJSON_LINE_BYTES) {
        throw std::length_error("NDJSON line exceeds maximum allowed limit of 65536 bytes");
    }

    // Strip trailing \r\n
    while (!line.empty() && (line.back() == '\n' || line.back() == '\r')) {
        line.remove_suffix(1);
    }

    if (line.empty()) {
        throw std::invalid_argument("Empty NDJSON line");
    }

    validate_json_no_duplicate_keys(line);

    // Simple robust tag extractor
    if (line.find("\"type\":\"request\"") != std::string_view::npos) {
        RequestEnvelope req;
        size_t id_pos = line.find("\"id\":");
        if (id_pos != std::string_view::npos) {
            req.request_id = std::stoull(std::string(line.substr(id_pos + 5)));
        }
        size_t m_pos = line.find("\"method\":\"");
        if (m_pos != std::string_view::npos) {
            size_t m_end = line.find("\"", m_pos + 10);
            if (m_end != std::string_view::npos) {
                req.method = std::string(line.substr(m_pos + 10, m_end - (m_pos + 10)));
            }
        }
        size_t p_pos = line.find("\"params\":");
        if (p_pos != std::string_view::npos) {
            req.params_json = std::string(line.substr(p_pos + 9));
            if (!req.params_json.empty() && req.params_json.back() == '}') {
                req.params_json.pop_back();
            }
        }
        return req;
    } else if (line.find("\"type\":\"progress\"") != std::string_view::npos) {
        ProgressEnvelope prog;
        size_t id_pos = line.find("\"id\":");
        if (id_pos != std::string_view::npos) {
            prog.request_id = std::stoull(std::string(line.substr(id_pos + 5)));
        }
        size_t f_pos = line.find("\"fraction\":");
        if (f_pos != std::string_view::npos) {
            prog.fraction = std::stod(std::string(line.substr(f_pos + 11)));
        }
        size_t s_pos = line.find("\"stage\":\"");
        if (s_pos != std::string_view::npos) {
            size_t s_end = line.find("\"", s_pos + 9);
            if (s_end != std::string_view::npos) {
                prog.stage = std::string(line.substr(s_pos + 9, s_end - (s_pos + 9)));
            }
        }
        size_t msg_pos = line.find("\"message\":\"");
        if (msg_pos != std::string_view::npos) {
            size_t msg_end = line.find("\"", msg_pos + 11);
            if (msg_end != std::string_view::npos) {
                prog.message = std::string(line.substr(msg_pos + 11, msg_end - (msg_pos + 11)));
            }
        }
        return prog;
    } else if (line.find("\"type\":\"response\"") != std::string_view::npos) {
        ResponseEnvelope resp;
        size_t id_pos = line.find("\"id\":");
        if (id_pos != std::string_view::npos) {
            resp.request_id = std::stoull(std::string(line.substr(id_pos + 5)));
        }
        size_t r_pos = line.find("\"result\":");
        if (r_pos != std::string_view::npos) {
            resp.result_json = std::string(line.substr(r_pos + 9));
            if (!resp.result_json.empty() && resp.result_json.back() == '}') {
                resp.result_json.pop_back();
            }
        }
        return resp;
    } else if (line.find("\"type\":\"error\"") != std::string_view::npos) {
        ErrorEnvelope err;
        size_t id_pos = line.find("\"id\":");
        if (id_pos != std::string_view::npos) {
            err.request_id = std::stoull(std::string(line.substr(id_pos + 5)));
        }
        size_t c_pos = line.find("\"code\":");
        if (c_pos != std::string_view::npos) {
            err.code = std::stol(std::string(line.substr(c_pos + 7)));
        }
        size_t msg_pos = line.find("\"message\":\"");
        if (msg_pos != std::string_view::npos) {
            size_t msg_end = line.find("\"", msg_pos + 11);
            if (msg_end != std::string_view::npos) {
                err.message = std::string(line.substr(msg_pos + 11, msg_end - (msg_pos + 11)));
            }
        }
        return err;
    }

    throw std::invalid_argument("Unrecognized envelope type in NDJSON line");
}

} // namespace avs::core

