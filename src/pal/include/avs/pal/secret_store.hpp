#pragma once

#include <memory>
#include <optional>
#include <string>

namespace avs::pal {

class ISecretStore {
public:
    virtual ~ISecretStore() = default;
    virtual void store_secret(const std::string& service, const std::string& account, const std::string& secret) = 0;
    virtual std::optional<std::string> retrieve_secret(const std::string& service, const std::string& account) = 0;
    virtual bool delete_secret(const std::string& service, const std::string& account) = 0;

    void set_secret(const std::string& key, const std::string& secret) {
        store_secret("ai_vocal_studio", key, secret);
    }
    std::optional<std::string> get_secret(const std::string& key) {
        return retrieve_secret("ai_vocal_studio", key);
    }
    bool delete_secret(const std::string& key) {
        return delete_secret("ai_vocal_studio", key);
    }
};

using SecretStore = ISecretStore;

[[nodiscard]] std::unique_ptr<ISecretStore> create_platform_secret_store();
[[nodiscard]] std::unique_ptr<ISecretStore> create_mock_secret_store();

inline std::unique_ptr<ISecretStore> create_secret_store() {
    return create_platform_secret_store();
}

} // namespace avs::pal

