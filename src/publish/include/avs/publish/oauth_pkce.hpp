#pragma once

#include "avs/pal/secret_store.hpp"
#include <chrono>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace avs::publish {

struct PkceChallenge {
    std::string code_verifier;
    std::string code_challenge;
    std::string method{"S256"};
};

struct OAuthTokens {
    std::string access_token;
    std::string refresh_token;
    int64_t expires_in{3600};
    std::string token_type{"Bearer"};
};

struct CallbackResult {
    bool success{false};
    std::string code;
    std::string state;
    std::string error;
};

class OAuthPkceHandler {
public:
    OAuthPkceHandler();
    ~OAuthPkceHandler();

    // RFC 7636 PKCE S256 verifier and challenge generation
    [[nodiscard]] static PkceChallenge generate_pkce_challenge();
    [[nodiscard]] static std::string compute_s256_challenge(std::string_view verifier);
    [[nodiscard]] static std::string base64url_encode(const std::vector<uint8_t>& data);
    [[nodiscard]] static std::string generate_random_state();

    // Authorization URL builder
    [[nodiscard]] static std::string build_authorization_url(
        const std::string& client_id,
        const std::string& redirect_uri,
        const std::string& scope,
        const std::string& state,
        const std::string& code_challenge);

    // Ephemeral loopback listener (127.0.0.1:0)
    bool start_ephemeral_listener(uint16_t port = 0);
    [[nodiscard]] bool is_listening() const noexcept;
    [[nodiscard]] uint16_t bound_port() const noexcept;
    [[nodiscard]] std::string redirect_uri() const;

    // Waits for redirect callback and validates CSRF state token
    [[nodiscard]] CallbackResult wait_for_callback(
        const std::string& expected_state,
        std::chrono::milliseconds timeout = std::chrono::milliseconds(30000));

    void stop_listener();

    // Secret storage for OAuth refresh tokens
    static bool store_refresh_token(avs::pal::SecretStore& secret_store, const std::string& refresh_token);
    [[nodiscard]] static std::optional<std::string> get_refresh_token(avs::pal::SecretStore& secret_store);
    static bool clear_refresh_token(avs::pal::SecretStore& secret_store);

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace avs::publish

