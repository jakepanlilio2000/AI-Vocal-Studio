#include "avs/publish/oauth_pkce.hpp"
#include "avs/core/sha256.hpp"

#include <algorithm>
#include <chrono>
#include <cstring>
#include <random>
#include <sstream>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winsock2.h>
#include <ws2tcpip.h>
#pragma comment(lib, "ws2_32.lib")
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

namespace avs::publish {

namespace {

constexpr const char* REFRESH_TOKEN_SECRET_KEY = "avs_youtube_oauth_refresh_token";

std::vector<uint8_t> hex_to_bytes(std::string_view hex) {
    std::vector<uint8_t> bytes;
    bytes.reserve(hex.size() / 2);
    for (size_t i = 0; i + 1 < hex.size(); i += 2) {
        auto high_nibble = [](char c) -> uint8_t {
            if (c >= '0' && c <= '9') return static_cast<uint8_t>(c - '0');
            if (c >= 'a' && c <= 'f') return static_cast<uint8_t>(c - 'a' + 10);
            if (c >= 'A' && c <= 'F') return static_cast<uint8_t>(c - 'A' + 10);
            return 0;
        };
        uint8_t b = (high_nibble(hex[i]) << 4) | high_nibble(hex[i + 1]);
        bytes.push_back(b);
    }
    return bytes;
}

std::string url_encode(std::string_view value) {
    std::ostringstream escaped;
    for (char c : value) {
        if (std::isalnum(static_cast<unsigned char>(c)) || c == '-' || c == '_' || c == '.' || c == '~') {
            escaped << c;
        } else {
            escaped << '%' << std::uppercase << std::hex << (static_cast<int>(static_cast<unsigned char>(c)) & 0xFF);
        }
    }
    return escaped.str();
}

} // namespace

struct OAuthPkceHandler::Impl {
#ifdef _WIN32
    SOCKET listen_sock{INVALID_SOCKET};
    bool wsa_initialized{false};
#else
    int listen_sock{-1};
#endif
    uint16_t port{0};

    Impl() {
#ifdef _WIN32
        WSADATA wsa;
        if (WSAStartup(MAKEWORD(2, 2), &wsa) == 0) {
            wsa_initialized = true;
        }
#endif
    }

    ~Impl() {
        close_sock();
#ifdef _WIN32
        if (wsa_initialized) {
            WSACleanup();
            wsa_initialized = false;
        }
#endif
    }

    void close_sock() {
#ifdef _WIN32
        if (listen_sock != INVALID_SOCKET) {
            closesocket(listen_sock);
            listen_sock = INVALID_SOCKET;
        }
#else
        if (listen_sock >= 0) {
            close(listen_sock);
            listen_sock = -1;
        }
#endif
        port = 0;
    }
};

OAuthPkceHandler::OAuthPkceHandler()
    : impl_(std::make_unique<Impl>()) {
}

OAuthPkceHandler::~OAuthPkceHandler() = default;

PkceChallenge OAuthPkceHandler::generate_pkce_challenge() {
    static constexpr char charset[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~";
    std::random_device rd;
    std::mt19937 gen(rd());
    std::uniform_int_distribution<size_t> dist(0, sizeof(charset) - 2);

    std::string verifier;
    verifier.reserve(64);
    for (size_t i = 0; i < 64; ++i) {
        verifier += charset[dist(gen)];
    }

    PkceChallenge challenge;
    challenge.code_verifier = verifier;
    challenge.code_challenge = compute_s256_challenge(verifier);
    challenge.method = "S256";
    return challenge;
}

std::string OAuthPkceHandler::compute_s256_challenge(std::string_view verifier) {
    std::string hex_hash = avs::core::compute_sha256(verifier);
    std::vector<uint8_t> raw_bytes = hex_to_bytes(hex_hash);
    return base64url_encode(raw_bytes);
}

std::string OAuthPkceHandler::base64url_encode(const std::vector<uint8_t>& data) {
    static constexpr char kBase64UrlChars[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    std::string out;
    size_t i = 0;
    while (i < data.size()) {
        size_t remaining = data.size() - i;
        uint32_t b0 = data[i++];
        uint32_t b1 = (remaining > 1) ? data[i++] : 0;
        uint32_t b2 = (remaining > 2) ? data[i++] : 0;
        uint32_t triple = (b0 << 16) | (b1 << 8) | b2;

        out.push_back(kBase64UrlChars[(triple >> 18) & 0x3F]);
        out.push_back(kBase64UrlChars[(triple >> 12) & 0x3F]);
        if (remaining > 1) {
            out.push_back(kBase64UrlChars[(triple >> 6) & 0x3F]);
        }
        if (remaining > 2) {
            out.push_back(kBase64UrlChars[triple & 0x3F]);
        }
    }
    return out;
}

std::string OAuthPkceHandler::generate_random_state() {
    static constexpr char hex[] = "0123456789abcdef";
    std::random_device rd;
    std::mt19937 gen(rd());
    std::uniform_int_distribution<size_t> dist(0, 15);

    std::string state;
    state.reserve(32);
    for (size_t i = 0; i < 32; ++i) {
        state += hex[dist(gen)];
    }
    return state;
}

std::string OAuthPkceHandler::build_authorization_url(
    const std::string& client_id,
    const std::string& redirect_uri,
    const std::string& scope,
    const std::string& state,
    const std::string& code_challenge) {

    std::ostringstream ss;
    ss << "https://accounts.google.com/o/oauth2/v2/auth?"
       << "client_id=" << url_encode(client_id)
       << "&redirect_uri=" << url_encode(redirect_uri)
       << "&response_type=code"
       << "&scope=" << url_encode(scope)
       << "&state=" << url_encode(state)
       << "&code_challenge=" << url_encode(code_challenge)
       << "&code_challenge_method=S256"
       << "&access_type=offline"
       << "&prompt=consent";
    return ss.str();
}

bool OAuthPkceHandler::start_ephemeral_listener(uint16_t port) {
    impl_->close_sock();

#ifdef _WIN32
    impl_->listen_sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (impl_->listen_sock == INVALID_SOCKET) {
        return false;
    }
#else
    impl_->listen_sock = socket(AF_INET, SOCK_STREAM, 0);
    if (impl_->listen_sock < 0) {
        return false;
    }
#endif

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = htons(port);

    if (bind(impl_->listen_sock, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0) {
        impl_->close_sock();
        return false;
    }

    if (listen(impl_->listen_sock, 1) != 0) {
        impl_->close_sock();
        return false;
    }

    sockaddr_in bound_addr{};
    int len = sizeof(bound_addr);
    if (getsockname(impl_->listen_sock, reinterpret_cast<sockaddr*>(&bound_addr), &len) == 0) {
        impl_->port = ntohs(bound_addr.sin_port);
    }

    return true;
}

bool OAuthPkceHandler::is_listening() const noexcept {
#ifdef _WIN32
    return impl_->listen_sock != INVALID_SOCKET;
#else
    return impl_->listen_sock >= 0;
#endif
}

uint16_t OAuthPkceHandler::bound_port() const noexcept {
    return impl_->port;
}

std::string OAuthPkceHandler::redirect_uri() const {
    return "http://127.0.0.1:" + std::to_string(impl_->port) + "/callback";
}

CallbackResult OAuthPkceHandler::wait_for_callback(
    const std::string& expected_state,
    std::chrono::milliseconds timeout) {

    CallbackResult result;
    if (!is_listening()) {
        result.error = "Listener not started";
        return result;
    }

    fd_set read_fds;
    FD_ZERO(&read_fds);
#ifdef _WIN32
    FD_SET(impl_->listen_sock, &read_fds);
#else
    FD_SET(impl_->listen_sock, &read_fds);
#endif

    timeval tv{};
    tv.tv_sec = static_cast<long>(timeout.count() / 1000);
    tv.tv_usec = static_cast<long>((timeout.count() % 1000) * 1000);

    int select_res = select(static_cast<int>(impl_->listen_sock + 1), &read_fds, nullptr, nullptr, &tv);
    if (select_res <= 0) {
        result.error = (select_res == 0) ? "Callback timed out" : "Socket select error";
        return result;
    }

    sockaddr_in client_addr{};
    int client_len = sizeof(client_addr);
#ifdef _WIN32
    SOCKET client_sock = accept(impl_->listen_sock, reinterpret_cast<sockaddr*>(&client_addr), &client_len);
    if (client_sock == INVALID_SOCKET) {
        result.error = "Accept failed";
        return result;
    }
#else
    int client_sock = accept(impl_->listen_sock, reinterpret_cast<sockaddr*>(&client_addr), reinterpret_cast<socklen_t*>(&client_len));
    if (client_sock < 0) {
        result.error = "Accept failed";
        return result;
    }
#endif

    char buf[4096];
    int bytes_read = recv(client_sock, buf, sizeof(buf) - 1, 0);
    if (bytes_read <= 0) {
#ifdef _WIN32
        closesocket(client_sock);
#else
        close(client_sock);
#endif
        result.error = "Failed to read HTTP request";
        return result;
    }
    buf[bytes_read] = '\0';
    std::string req_str(buf);

    // Parse GET /callback?... HTTP/1.1
    std::string line;
    std::istringstream req_stream(req_str);
    std::getline(req_stream, line);

    std::string code;
    std::string state;

    size_t q_pos = line.find('?');
    size_t http_pos = line.find(" HTTP/");
    if (q_pos != std::string::npos && http_pos != std::string::npos && q_pos < http_pos) {
        std::string query = line.substr(q_pos + 1, http_pos - (q_pos + 1));
        std::istringstream q_stream(query);
        std::string pair;
        while (std::getline(q_stream, pair, '&')) {
            size_t eq = pair.find('=');
            if (eq != std::string::npos) {
                std::string k = pair.substr(0, eq);
                std::string v = pair.substr(eq + 1);
                if (k == "code") code = v;
                else if (k == "state") state = v;
            }
        }
    }

    // Formulate response
    std::string response_body;
    std::string status_line;

    if (state != expected_state) {
        status_line = "HTTP/1.1 400 Bad Request\r\n";
        response_body = "<html><body><h1>Authentication Failed</h1><p>CSRF state mismatch. Please close this window and try again.</p></body></html>";
        result.error = "CSRF state token mismatch";
        result.success = false;
    } else if (code.empty()) {
        status_line = "HTTP/1.1 400 Bad Request\r\n";
        response_body = "<html><body><h1>Authentication Failed</h1><p>No authorization code received.</p></body></html>";
        result.error = "Missing authorization code";
        result.success = false;
    } else {
        status_line = "HTTP/1.1 200 OK\r\n";
        response_body = "<html><body><h1>Authentication Successful</h1><p>You can now close this browser tab and return to AI-Vocal-Studio.</p></body></html>";
        result.success = true;
        result.code = code;
        result.state = state;
    }

    std::string http_response = status_line +
        "Content-Type: text/html; charset=utf-8\r\n" +
        "Content-Length: " + std::to_string(response_body.size()) + "\r\n" +
        "Connection: close\r\n\r\n" +
        response_body;

    send(client_sock, http_response.data(), static_cast<int>(http_response.size()), 0);

#ifdef _WIN32
    closesocket(client_sock);
#else
    close(client_sock);
#endif

    return result;
}

void OAuthPkceHandler::stop_listener() {
    impl_->close_sock();
}

bool OAuthPkceHandler::store_refresh_token(avs::pal::SecretStore& secret_store, const std::string& refresh_token) {
    secret_store.set_secret(REFRESH_TOKEN_SECRET_KEY, refresh_token);
    return true;
}

std::optional<std::string> OAuthPkceHandler::get_refresh_token(avs::pal::SecretStore& secret_store) {
    return secret_store.get_secret(REFRESH_TOKEN_SECRET_KEY);
}

bool OAuthPkceHandler::clear_refresh_token(avs::pal::SecretStore& secret_store) {
    return secret_store.delete_secret(REFRESH_TOKEN_SECRET_KEY);
}

} // namespace avs::publish

