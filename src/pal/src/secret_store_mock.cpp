#include "avs/pal/secret_store.hpp"
#include <map>
#include <mutex>

namespace avs::pal {

class MockSecretStore : public ISecretStore {
public:
    void store_secret(const std::string& service, const std::string& account, const std::string& secret) override {
        std::lock_guard<std::mutex> lock(mutex_);
        store_[{service, account}] = secret;
    }

    std::optional<std::string> retrieve_secret(const std::string& service, const std::string& account) override {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = store_.find({service, account});
        if (it != store_.end()) {
            return it->second;
        }
        return std::nullopt;
    }

    bool delete_secret(const std::string& service, const std::string& account) override {
        std::lock_guard<std::mutex> lock(mutex_);
        return store_.erase({service, account}) > 0;
    }

private:
    std::mutex mutex_;
    std::map<std::pair<std::string, std::string>, std::string> store_;
};

std::unique_ptr<ISecretStore> create_mock_secret_store() {
    return std::make_unique<MockSecretStore>();
}

} // namespace avs::pal

