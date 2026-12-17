#if defined(_WIN32)

#include "avs/pal/secret_store.hpp"
#ifndef WIN32_LEAN_AND_MEAN
    #define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <wincred.h>
#include <stdexcept>
#include <vector>

namespace avs::pal {

namespace {

std::wstring to_wstring(const std::string& str) {
    if (str.empty()) return {};
    int size = MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), nullptr, 0);
    std::wstring result(size, 0);
    MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), result.data(), size);
    return result;
}

std::wstring make_target_name(const std::string& service, const std::string& account) {
    return L"AI-Vocal-Studio/" + to_wstring(service) + L"/" + to_wstring(account);
}

} // namespace

class WinCredStore : public ISecretStore {
public:
    void store_secret(const std::string& service, const std::string& account, const std::string& secret) override {
        std::wstring target = make_target_name(service, account);
        std::wstring user = to_wstring(account);

        CREDENTIALW cred = {0};
        cred.Type = CRED_TYPE_GENERIC;
        cred.TargetName = const_cast<LPWSTR>(target.c_str());
        cred.UserName = const_cast<LPWSTR>(user.c_str());
        cred.CredentialBlobSize = static_cast<DWORD>(secret.size());
        cred.CredentialBlob = reinterpret_cast<LPBYTE>(const_cast<char*>(secret.data()));
        cred.Persist = CRED_PERSIST_LOCAL_MACHINE;

        if (!CredWriteW(&cred, 0)) {
            throw std::runtime_error("CredWriteW failed with error: " + std::to_string(GetLastError()));
        }
    }

    std::optional<std::string> retrieve_secret(const std::string& service, const std::string& account) override {
        std::wstring target = make_target_name(service, account);
        PCREDENTIALW pcred = nullptr;

        if (!CredReadW(target.c_str(), CRED_TYPE_GENERIC, 0, &pcred)) {
            DWORD err = GetLastError();
            if (err == ERROR_NOT_FOUND) {
                return std::nullopt;
            }
            throw std::runtime_error("CredReadW failed with error: " + std::to_string(err));
        }

        std::string secret(reinterpret_cast<char*>(pcred->CredentialBlob), pcred->CredentialBlobSize);
        CredFree(pcred);
        return secret;
    }

    bool delete_secret(const std::string& service, const std::string& account) override {
        std::wstring target = make_target_name(service, account);
        if (!CredDeleteW(target.c_str(), CRED_TYPE_GENERIC, 0)) {
            DWORD err = GetLastError();
            if (err == ERROR_NOT_FOUND) {
                return false;
            }
            throw std::runtime_error("CredDeleteW failed with error: " + std::to_string(err));
        }
        return true;
    }
};

std::unique_ptr<ISecretStore> create_platform_secret_store() {
    return std::make_unique<WinCredStore>();
}

} // namespace avs::pal

#endif

