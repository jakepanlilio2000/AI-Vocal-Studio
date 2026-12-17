#if defined(__APPLE__)

#include "avs/pal/secret_store.hpp"
#include <Security/Security.h>
#include <stdexcept>

namespace avs::pal {

class MacKeychainStore : public ISecretStore {
public:
    void store_secret(const std::string& service, const std::string& account, const std::string& secret) override {
        // Delete existing item first if present
        delete_secret(service, account);

        CFStringRef svc_cf = CFStringCreateWithCString(kCFAllocatorDefault, service.c_str(), kCFStringEncodingUTF8);
        CFStringRef acc_cf = CFStringCreateWithCString(kCFAllocatorDefault, account.c_str(), kCFStringEncodingUTF8);
        CFDataRef data_cf = CFDataCreate(kCFAllocatorDefault, reinterpret_cast<const UInt8*>(secret.data()), secret.size());

        const void* keys[] = {
            kSecClass,
            kSecAttrService,
            kSecAttrAccount,
            kSecValueData
        };
        const void* values[] = {
            kSecClassGenericPassword,
            svc_cf,
            acc_cf,
            data_cf
        };

        CFDictionaryRef query = CFDictionaryCreate(
            kCFAllocatorDefault,
            keys,
            values,
            4,
            &kCFTypeDictionaryKeyCallBacks,
            &kCFTypeDictionaryValueCallBacks
        );

        OSStatus status = SecItemAdd(query, nullptr);

        CFRelease(query);
        CFRelease(data_cf);
        CFRelease(acc_cf);
        CFRelease(svc_cf);

        if (status != errSecSuccess) {
            throw std::runtime_error("SecItemAdd failed with status: " + std::to_string(status));
        }
    }

    std::optional<std::string> retrieve_secret(const std::string& service, const std::string& account) override {
        CFStringRef svc_cf = CFStringCreateWithCString(kCFAllocatorDefault, service.c_str(), kCFStringEncodingUTF8);
        CFStringRef acc_cf = CFStringCreateWithCString(kCFAllocatorDefault, account.c_str(), kCFStringEncodingUTF8);

        const void* keys[] = {
            kSecClass,
            kSecAttrService,
            kSecAttrAccount,
            kSecReturnData,
            kSecMatchLimit
        };
        const void* values[] = {
            kSecClassGenericPassword,
            svc_cf,
            acc_cf,
            kCFBooleanTrue,
            kSecMatchLimitOne
        };

        CFDictionaryRef query = CFDictionaryCreate(
            kCFAllocatorDefault,
            keys,
            values,
            5,
            &kCFTypeDictionaryKeyCallBacks,
            &kCFTypeDictionaryValueCallBacks
        );

        CFTypeRef result = nullptr;
        OSStatus status = SecItemCopyMatching(query, &result);

        CFRelease(query);
        CFRelease(acc_cf);
        CFRelease(svc_cf);

        if (status == errSecItemNotFound) {
            return std::nullopt;
        }
        if (status != errSecSuccess || result == nullptr) {
            throw std::runtime_error("SecItemCopyMatching failed with status: " + std::to_string(status));
        }

        CFDataRef data_ref = static_cast<CFDataRef>(result);
        const UInt8* bytes = CFDataGetBytePtr(data_ref);
        CFIndex length = CFDataGetLength(data_ref);
        std::string secret(reinterpret_cast<const char*>(bytes), length);
        CFRelease(data_ref);

        return secret;
    }

    bool delete_secret(const std::string& service, const std::string& account) override {
        CFStringRef svc_cf = CFStringCreateWithCString(kCFAllocatorDefault, service.c_str(), kCFStringEncodingUTF8);
        CFStringRef acc_cf = CFStringCreateWithCString(kCFAllocatorDefault, account.c_str(), kCFStringEncodingUTF8);

        const void* keys[] = {
            kSecClass,
            kSecAttrService,
            kSecAttrAccount
        };
        const void* values[] = {
            kSecClassGenericPassword,
            svc_cf,
            acc_cf
        };

        CFDictionaryRef query = CFDictionaryCreate(
            kCFAllocatorDefault,
            keys,
            values,
            3,
            &kCFTypeDictionaryKeyCallBacks,
            &kCFTypeDictionaryValueCallBacks
        );

        OSStatus status = SecItemDelete(query);

        CFRelease(query);
        CFRelease(acc_cf);
        CFRelease(svc_cf);

        return (status == errSecSuccess);
    }
};

std::unique_ptr<ISecretStore> create_platform_secret_store() {
    return std::make_unique<MacKeychainStore>();
}

} // namespace avs::pal

#endif

